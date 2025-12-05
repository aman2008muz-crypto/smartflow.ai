# backend/app.py
from flask import Flask, jsonify, request, send_from_directory
import random, os, math, time
from datetime import datetime

app = Flask(
    __name__,
    static_folder="../frontend",
    static_url_path="/frontend"
)

# --- Simulated intersections (Noida-ish sample) ---
INTERSECTIONS = [
    {"id":"I1","name":"Sector 62","lat":28.5676, "lon":77.3215},
    {"id":"I2","name":"Sector 18","lat":28.5693, "lon":77.3260},
    {"id":"I3","name":"Sector 1","lat":28.5846, "lon":77.3155},
    {"id":"I4","name":"Sector 44","lat":28.5599, "lon":77.3210},
    {"id":"I5","name":"Sector 137","lat":28.5133, "lon":77.3943}
]

# --- Simulated parking lots ---
PARKING_LOTS = [
    {"id":"P1","name":"Metro Mall Parking", "lat":28.5690, "lon":77.3250, "capacity":120},
    {"id":"P2","name":"City Plaza Lot", "lat":28.5670, "lon":77.3220, "capacity":80},
    {"id":"P3","name":"Sector 1 Surface", "lat":28.5847, "lon":77.3150, "capacity":40}
]

# Helper: approximate degrees -> meters
def deg2meters(d):
    return d * 111000

def distance_m(lat1, lon1, lat2, lon2):
    return math.sqrt((lat1-lat2)**2 + (lon1-lon2)**2) * 111000

# --- Live traffic generator (on-demand) ---
def generate_live_traffic():
    out = []
    ts = int(time.time())
    for idx, inter in enumerate(INTERSECTIONS):
        # traffic_count: base varies by index + sine-like variation by seconds
        base = 40 + idx*15
        variance = int(30 * math.fabs(math.sin(ts/30 + idx)))
        traffic = max(5, base + random.randint(-10, 20) + variance)
        out.append({
            "id": inter["id"],
            "name": inter["name"],
            "lat": inter["lat"],
            "lon": inter["lon"],
            "traffic_count": traffic,
            # normalize a congestion percent
            "congestion_pct": min(100, int((traffic / 120.0) * 100))
        })
    return out

@app.route('/')
def home():
    return "SmartFlow backend running!"

# --- API: live traffic feed (frontend polls this) ---
@app.route('/api/traffic', methods=['GET'])
def api_traffic():
    return jsonify({"data": generate_live_traffic(), "timestamp": datetime.utcnow().isoformat()})

# --- API: Optimize (keeps previous simple behavior) ---
@app.route('/api/optimize', methods=['POST'])
def api_optimize():
    # simple logic, use current simulated traffic to create suggestions
    traffic = generate_live_traffic()
    recs = []
    for t in traffic:
        pct = t["congestion_pct"]
        if pct > 75:
            action = f"Increase green by {min(35, int((pct-65)//1.5))} sec"
        elif pct > 45:
            action = f"Increase green by {min(18, int((pct-40)//1.3))} sec"
        else:
            action = "No change"
        recs.append({"intersection": t["name"], "prediction": pct, "action": action})
    recs = sorted(recs, key=lambda r:-r["prediction"])
    return jsonify({"recommendations": recs[:5], "prediction": f"{recs[0]['prediction']}%"})

# --- API: route (existing) ---
@app.route('/api/route', methods=['POST'])
def api_route():
    data = request.get_json()
    if not data or 'lat' not in data or 'lon' not in data:
        return jsonify({"error":"missing lat/lon"}), 400
    user_lat = float(data['lat']); user_lon = float(data['lon'])
    nearest = None; nearest_inter = None; min_dist = float("inf")
    for inter in INTERSECTIONS:
        d = distance_m(user_lat, user_lon, inter["lat"], inter["lon"])
        if d < min_dist:
            min_dist = d; nearest = inter["name"]; nearest_inter = inter
    suggestion = "Route is clear." if min_dist < 500 else "Might face traffic, be cautious."
    return jsonify({
        "nearest": nearest,
        "inter_lat": nearest_inter["lat"],
        "inter_lon": nearest_inter["lon"],
        "distance": int(min_dist),
        "suggestion": suggestion
    })

# --- API: parking (nearest lots, simulated occupancy) ---
@app.route('/api/parking', methods=['GET'])
def api_parking():
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    if lat is None or lon is None:
        return jsonify({"error":"pass lat & lon as query params"}), 400
    lots = []
    for lot in PARKING_LOTS:
        dist = distance_m(lat, lon, lot["lat"], lot["lon"])
        # simulate occupancy as random but consistent-ish using time
        free = max(0, lot["capacity"] - random.randint(0, int(lot["capacity"]*0.9)))
        walk_mins = max(1, int(dist/80))  # walking speed ~1.2m/s => ~72m/min, approx
        lots.append({
            "id": lot["id"],
            "name": lot["name"],
            "distance_m": int(dist),
            "available_slots": free,
            "walk_mins": walk_mins,
            "lat": lot["lat"],
            "lon": lot["lon"]
        })
    lots = sorted(lots, key=lambda l: l["distance_m"])
    return jsonify({"lots": lots})

# --- API: preempt (emergency vehicle) ---
@app.route('/api/preempt', methods=['POST'])
def api_preempt():
    data = request.get_json()
    if not data or 'lat' not in data or 'lon' not in data or 'destination' not in data:
        return jsonify({"error":"require lat, lon and destination"}), 400
    src_lat = float(data['lat']); src_lon = float(data['lon'])
    dest = data['destination']; dest_lat = float(dest['lat']); dest_lon = float(dest['lon'])
    # simple "route": pick intersections that are within threshold of the straight line
    # We'll compute projection distance to the line connecting src-dest and pick ones under 0.5km and between src/dest
    selected = []
    total_len = max(1e-6, distance_m(src_lat, src_lon, dest_lat, dest_lon))
    for inter in INTERSECTIONS:
        # distance from intersection to src-dest line (approx degs->meters)
        # use vector projection in lat/lon (approx)
        x1,y1 = src_lat, src_lon
        x2,y2 = dest_lat, dest_lon
        x0,y0 = inter["lat"], inter["lon"]
        # parameter t of projection of point0 onto line 1-2
        denom = ( (x2-x1)**2 + (y2-y1)**2 )
        if denom == 0:
            t = 0
        else:
            t = ((x0-x1)*(x2-x1) + (y0-y1)*(y2-y1)) / denom
        # only consider points between src and dest (0<=t<=1) or close to endpoints
        proj_lat = x1 + t*(x2-x1)
        proj_lon = y1 + t*(y2-y1)
        perp_dist = distance_m(x0,y0, proj_lat, proj_lon)
        along_dist = distance_m(src_lat, src_lon, proj_lat, proj_lon)
        if (t>=-0.15 and t<=1.15) and perp_dist < 700:  # within ~700m of route
            # suggest preemption stronger if nearer to vehicle
            score = max(0, 100 - int(perp_dist/10))
            increase_sec = min(60, max(10, int((100 - perp_dist/10)/3))) if perp_dist < 700 else 0
            selected.append({
                "intersection": inter["name"],
                "lat": inter["lat"],
                "lon": inter["lon"],
                "perp_dist_m": int(perp_dist),
                "along_dist_m": int(along_dist),
                "action": f"increase_green:{increase_sec}"
            })
    # sort by along_dist (closest first)
    selected = sorted(selected, key=lambda s: s["along_dist_m"])
    eta_minutes = max(1, int(total_len/1000*3))  # naive ETA: 3 min per km
    return jsonify({"route": selected, "eta_minutes": eta_minutes})

# serve frontend static files
@app.route('/frontend/<path:filename>')
def serve_frontend(filename):
    frontend_path = os.path.join(os.getcwd(), "../frontend")
    return send_from_directory(frontend_path, filename)

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
