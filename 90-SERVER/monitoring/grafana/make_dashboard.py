# Writes the "GPU server" Grafana dashboard. Edit here, then:
#   python3 monitoring/grafana/make_dashboard.py monitoring/grafana/dashboards/sim-server.json
# (Grafana reloads it by itself.)
import json, sys
DS = {"type": "prometheus", "uid": "prometheus"}
panels = []
pid = [0]
y = [0]

def nid():
    pid[0] += 1
    return pid[0]

def row(title):
    panels.append({"type": "row", "title": title, "id": nid(), "collapsed": False,
                   "gridPos": {"x": 0, "y": y[0], "w": 24, "h": 1}, "panels": []})
    y[0] += 1

def T(expr, legend="", ref="A", instant=False, fmt=None):
    t = {"datasource": DS, "expr": expr, "legendFormat": legend, "refId": ref}
    if instant:
        t["instant"] = True; t["range"] = False
    if fmt:
        t["format"] = fmt
    return t

def panel(kind, title, targets, x, w, h, unit=None, extra=None, desc=None, options=None, defaults=None):
    p = {"type": kind, "title": title, "id": nid(), "datasource": DS,
         "gridPos": {"x": x, "y": y[0], "w": w, "h": h}, "targets": targets,
         "fieldConfig": {"defaults": {}, "overrides": []}, "options": options or {}}
    if unit:
        p["fieldConfig"]["defaults"]["unit"] = unit
    if defaults:
        p["fieldConfig"]["defaults"].update(defaults)
    if desc:
        p["description"] = desc
    if extra:
        p.update(extra)
    panels.append(p)
    return p

def ts(title, targets, x, w, h=8, unit=None, stack=False, desc=None, min0=True):
    d = {"custom": {"fillOpacity": 25 if stack else 8, "lineWidth": 1,
                    "stacking": {"mode": "normal" if stack else "none"}, "showPoints": "never"}}
    if min0:
        d["min"] = 0
    return panel("timeseries", title, targets, x, w, h, unit, desc=desc, defaults=d,
                 options={"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi", "sort": "desc"}})

def stat(title, targets, x, w=4, h=4, unit=None, thresholds=None, desc=None, decimals=None):
    d = {"color": {"mode": "fixed", "fixedColor": "blue"}}
    if thresholds:
        d["thresholds"] = {"mode": "absolute", "steps": thresholds}
        d["color"] = {"mode": "thresholds"}
    if decimals is not None:
        d["decimals"] = decimals
    return panel("stat", title, targets, x, w, h, unit, desc=desc, defaults=d,
                 options={"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "area", "textMode": "value_and_name" if len(targets) > 1 else "auto"})

def gauge(title, expr, x, w=4, h=4, desc=None):
    return panel("gauge", title, [T(expr)], x, w, h, "percentunit", desc=desc,
                 defaults={"min": 0, "max": 1, "thresholds": {"mode": "absolute", "steps": [
                     {"color": "green", "value": None}, {"color": "orange", "value": 0.75}, {"color": "red", "value": 0.9}]}},
                 options={"reduceOptions": {"calcs": ["lastNotNull"]}})

GREEN_RED = lambda o, r: [{"color": "green", "value": None}, {"color": "orange", "value": o}, {"color": "red", "value": r}]
HOST_NET = 'device!~"lo|veth.*|br-.*|docker.*|sim-.*"'
S = 'container_label_sim_session_id!=""'
by_session = lambda e: f'sum by (session_id) (label_replace({e}, "session_id", "$1", "container_label_sim_session_id", "(.+)"))'

# ---------------------------------------------------------------- server
row("Server")
stat("Sessions running", [T('sum(sim_sessions{status="running"})')], 0, desc="Sessions with status running")
stat("Queued", [T('sum(sim_sessions{status="queued"}) + sum(sim_sessions{status="starting"})')], 4, desc="Queued or starting",
     thresholds=GREEN_RED(1, 3))
stat("Slots used", [T("sim_slots_used", "used"), T("sim_slots_total", "total", "B")], 8, desc="Session slots in use / total (SIM_SLOTS)")
gauge("GPU memory used", "1 - sum(sim_gpu_memory_free_bytes) / sum(sim_gpu_memory_total_bytes)", 12)
gauge("Host RAM used", "1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes", 16)
gauge("Host CPU used", '1 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m]))', 20)
y[0] += 4
stat("GPU temperature", [T("sim_gpu_temperature_celsius", "{{node}}")], 0, unit="celsius", thresholds=GREEN_RED(75, 85))
stat("GPU power", [T("sim_gpu_power_watts", "{{node}}")], 4, unit="watt")
stat("GPU memory free", [T("sum(sim_gpu_memory_free_bytes)")], 8, unit="bytes")
stat("Host RAM free", [T("node_memory_MemAvailable_bytes")], 12, unit="bytes")
stat("Disk free (/)", [T('node_filesystem_avail_bytes{mountpoint="/"}')], 16, unit="bytes", desc="Images, workspaces and data share this disk")
stat("Uptime", [T("time() - node_boot_time_seconds")], 20, unit="s", decimals=0)
y[0] += 4
ts("Host CPU and RAM", [T('1 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m]))', "CPU"),
                        T("1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes", "RAM", "B")], 0, 8, unit="percentunit")
ts("GPU use", [T("sim_gpu_utilization_ratio", "GPU {{node}}"), T("sim_gpu_encoder_utilization_ratio", "video encoder {{node}}", "B")], 8, 8,
   unit="percentunit", desc="The encoder makes the desktops' video")
ts("Network (host)", [T(f"sum(rate(node_network_transmit_bytes_total{{{HOST_NET}}}[1m])) * 8", "out"),
                      T(f"sum(rate(node_network_receive_bytes_total{{{HOST_NET}}}[1m])) * 8", "in", "B")], 16, 8, unit="bps",
   desc="Mostly desktop video going out")
y[0] += 8

# ---------------------------------------------------------------- GPU nodes
row("GPU nodes")
stat("Nodes online", [T("sum(sim_node_up)", "online"), T("count(sim_node_up)", "total", "B")], 0, h=6,
     desc="GPU machines that answer / all of them (this server is \"local\"). Add one with scripts/add-node.sh")
nodes = panel("table", "GPU machines", [
    T("max by (node, remote) (sim_node_up)", "", "A", True, "table"),
    T("max by (node) (sim_node_enabled)", "", "B", True, "table"),
    T("max by (node) (sim_node_sessions)", "", "C", True, "table"),
    T("max by (node) (sim_node_cpus_reserved)", "", "D", True, "table"),
    T("max by (node) (sim_node_cpus_budget)", "", "E", True, "table"),
    T("max by (node) (sim_node_memory_reserved_bytes)", "", "F", True, "table"),
    T("max by (node) (sim_node_memory_budget_bytes)", "", "G", True, "table"),
    T("max by (node, name) (sim_gpu_memory_free_bytes)", "", "H", True, "table"),
    T("max by (node) (sim_gpu_memory_total_bytes)", "", "I", True, "table"),
    T("max by (node) (sim_gpu_temperature_celsius)", "", "J", True, "table"),
], 4, 20, 6, desc="Reserved = what running sessions were given; budget = what sessions may use on that machine")
nodes["transformations"] = [
    {"id": "joinByField", "options": {"byField": "node", "mode": "outer"}},
    {"id": "organize", "options": {
        "excludeByName": {f"Time{s}": True for s in ["", " 1", " 2", " 3", " 4", " 5", " 6", " 7", " 8", " 9", " 10"]},
        "indexByName": {"node": 0, "Value #A": 1, "Value #B": 2, "remote": 3, "name": 4, "Value #C": 5, "Value #D": 6, "Value #E": 7,
                        "Value #F": 8, "Value #G": 9, "Value #H": 10, "Value #I": 11, "Value #J": 12},
        "renameByName": {"node": "Node", "remote": "Other machine", "name": "GPU", "Value #A": "Online", "Value #B": "New sessions",
                         "Value #C": "Sessions", "Value #D": "CPUs reserved", "Value #E": "CPUs budget",
                         "Value #F": "RAM reserved", "Value #G": "RAM budget", "Value #H": "GPU memory free",
                         "Value #I": "GPU memory", "Value #J": "GPU temp."}}},
]
yes_no = lambda no_color: [{"id": "mappings", "value": [{"type": "value", "options": {
    "0": {"text": "no", "color": no_color}, "1": {"text": "yes", "color": "green"}}}]}, {"id": "custom.cellOptions", "value": {"type": "color-text"}}]
nodes["fieldConfig"]["overrides"] = [
    {"matcher": {"id": "byName", "options": "Online"}, "properties": yes_no("red")},
    {"matcher": {"id": "byName", "options": "New sessions"}, "properties": yes_no("orange")},
    {"matcher": {"id": "byRegexp", "options": "RAM.*|GPU memory.*"}, "properties": [{"id": "unit", "value": "bytes"}]},
    {"matcher": {"id": "byName", "options": "GPU temp."}, "properties": [{"id": "unit", "value": "celsius"}]},
]
nodes["options"] = {"showHeader": True, "cellHeight": "sm"}
y[0] += 6

# ---------------------------------------------------------------- sessions
row("Sessions")
tbl = panel("table", "Running sessions", [
    T("max by (session_id, user_id, environment_id, node) (sim_session_info)", "", "A", True, "table"),
    T("max by (session_id) (sim_session_desktop_connected)", "", "B", True, "table"),
    T("max by (session_id) (sim_session_ros_connections)", "", "C", True, "table"),
    T(by_session(f"rate(container_cpu_usage_seconds_total{{{S}}}[1m])"), "", "D", True, "table"),
    T(by_session(f"container_memory_working_set_bytes{{{S}}}"), "", "E", True, "table"),
    T("sum by (session_id) (sim_session_vram_bytes)", "", "F", True, "table"),
    T(by_session(f"rate(container_network_transmit_bytes_total{{{S}}}[1m]) * 8"), "", "G", True, "table"),
], 0, 24, 7, desc="One row per running session. CPU in cores; network is mostly the desktop video. CPU, RAM and network only for sessions on this server (cAdvisor runs here)")
tbl["transformations"] = [
    {"id": "joinByField", "options": {"byField": "session_id", "mode": "outer"}},
    {"id": "organize", "options": {
        "excludeByName": {"Time": True, "Time 1": True, "Time 2": True, "Time 3": True, "Time 4": True, "Time 5": True,
                          "Time 6": True, "Time 7": True, "Value #A": True},
        "indexByName": {"session_id": 0, "user_id": 1, "environment_id": 2, "node": 3, "Value #B": 4, "Value #C": 5,
                        "Value #D": 6, "Value #E": 7, "Value #F": 8, "Value #G": 9},
        "renameByName": {"session_id": "Session", "user_id": "User", "environment_id": "Environment", "node": "Node",
                         "Value #B": "Desktop open", "Value #C": "ROS clients", "Value #D": "CPU (cores)",
                         "Value #E": "RAM", "Value #F": "GPU memory", "Value #G": "Network out"}}},
]
tbl["fieldConfig"]["overrides"] = [
    {"matcher": {"id": "byName", "options": "RAM"}, "properties": [{"id": "unit", "value": "bytes"}]},
    {"matcher": {"id": "byName", "options": "GPU memory"}, "properties": [{"id": "unit", "value": "bytes"}]},
    {"matcher": {"id": "byName", "options": "Network out"}, "properties": [{"id": "unit", "value": "bps"}]},
    {"matcher": {"id": "byName", "options": "CPU (cores)"}, "properties": [{"id": "decimals", "value": 2}]},
    {"matcher": {"id": "byName", "options": "Desktop open"}, "properties": [
        {"id": "mappings", "value": [{"type": "value", "options": {"0": {"text": "no", "color": "text"}, "1": {"text": "yes", "color": "green"}}}]},
        {"id": "custom.cellOptions", "value": {"type": "color-text"}}]},
]
tbl["options"] = {"showHeader": True, "cellHeight": "sm"}
y[0] += 7
ts("CPU by session", [T(by_session(f"rate(container_cpu_usage_seconds_total{{{S}}}[1m])"), "{{session_id}}")], 0, 8, unit="none",
   desc="Cores in use")
ts("RAM by session", [T(by_session(f"container_memory_working_set_bytes{{{S}}}"), "{{session_id}}")], 8, 8, unit="bytes")
ts("GPU memory by session", [T("sim_session_vram_bytes", "{{session_id}} ({{user_id}})"),
                             T("sum(sim_gpu_memory_total_bytes - sim_gpu_memory_free_bytes)", "GPU total used", "B")], 16, 8, unit="bytes",
   desc="Per session from the GPU's process list; the total also counts what is not in a session (host desktop, etc.)")
y[0] += 8
ts("Network out by session", [T(by_session(f"rate(container_network_transmit_bytes_total{{{S}}}[1m]) * 8"), "{{session_id}}")], 0, 12, unit="bps",
   desc="Desktop video and ROS traffic")
ts("Sessions by status", [T('sim_sessions{status=~"queued|starting|running"}', "{{status}}")], 12, 12, stack=True, unit="none")
y[0] += 8

# ---------------------------------------------------------------- users
row("Users")
bar = panel("bargauge", "Minutes used in the selected time range, by user",
            [T("sort_desc(sum by (user_id) (increase(sim_usage_minutes_total[$__range])) > 0)", "{{user_id}}", "A", True)],
            0, 8, 8, unit="m", desc="Session minutes (running time) in the time range at the top right",
            options={"orientation": "horizontal", "displayMode": "gradient", "reduceOptions": {"calcs": ["lastNotNull"]}, "showUnfilled": True})
panel("bargauge", "Minutes used in the selected time range, by environment",
      [T("sort_desc(sum by (environment_id) (increase(sim_usage_minutes_total[$__range])) > 0)", "{{environment_id}}", "A", True)],
      8, 8, 8, unit="m", options={"orientation": "horizontal", "displayMode": "gradient", "reduceOptions": {"calcs": ["lastNotNull"]}, "showUnfilled": True})
panel("table", "Total minutes by user (all time)", [T("sum by (user_id) (sim_usage_minutes_total)", "", "A", True, "table")], 16, 8, 8,
      options={"sortBy": [{"displayName": "Minutes", "desc": True}]},
      extra={"transformations": [{"id": "organize", "options": {"excludeByName": {"Time": True},
                                                               "renameByName": {"user_id": "User", "Value": "Minutes"}}}]},
      defaults={"decimals": 1})
y[0] += 8
ts("CPU by user", [T(f'sum by (user_id) (label_replace(rate(container_cpu_usage_seconds_total{{{S}}}[1m]), "user_id", "$1", "container_label_sim_user_id", "(.+)"))', "{{user_id}}")],
   0, 12, unit="none", stack=True, desc="Cores in use by each user's sessions")
ts("RAM by user", [T(f'sum by (user_id) (label_replace(container_memory_working_set_bytes{{{S}}}, "user_id", "$1", "container_label_sim_user_id", "(.+)"))', "{{user_id}}")],
   12, 12, unit="bytes", stack=True)
y[0] += 8

dash = {"title": "GPU server", "uid": "sim-server", "tags": ["sim"], "timezone": "browser", "schemaVersion": 39,
        "refresh": "30s", "time": {"from": "now-6h", "to": "now"}, "editable": True, "panels": panels,
        "description": "Server resources, sessions and users (90-SERVER). Generated by monitoring/grafana/make_dashboard.py"}
json.dump(dash, open(sys.argv[1], "w"), indent=1)
print(len(panels), "panels")
