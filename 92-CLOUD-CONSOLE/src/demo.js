// Datos de demostración realistas para la exposición (Modo Demo).
const rnd = (a, b) => Math.round(a + Math.random() * (b - a))

export const demoNodes = () => [
  { id: 'gpu-node-01', name: 'gpu-node-01 · RTX 4090', gpus: 2, gpus_free: 1, vram_total_mb: 49152, vram_used_mb: rnd(18000, 30000), cpu_percent: rnd(30, 70), ram_total_mb: 131072, ram_used_mb: rnd(50000, 90000), status: 'ready' },
  { id: 'gpu-node-02', name: 'gpu-node-02 · A5000', gpus: 2, gpus_free: 2, vram_total_mb: 49152, vram_used_mb: rnd(2000, 9000), cpu_percent: rnd(8, 30), ram_total_mb: 131072, ram_used_mb: rnd(15000, 40000), status: 'ready' },
  { id: 'gpu-node-03', name: 'gpu-node-03 · RTX 3090', gpus: 1, gpus_free: 0, vram_total_mb: 24576, vram_used_mb: rnd(21000, 24000), cpu_percent: rnd(70, 95), ram_total_mb: 65536, ram_used_mb: rnd(45000, 60000), status: 'busy' },
]

export const demoCapacity = { gpus_free: 3, gpus_total: 5, sessions_active: 3, slots_available: 3, admission: 'open' }

const ros = (distro = 'jazzy', topics = []) => ({ distro, topics })
export const demoEnvs = [
  { id: 'gazebo-diff-drive', name: 'Gazebo Diff Drive', description: 'Robot diferencial con odometría y LiDAR.', tags: ['gazebo', 'ros2-jazzy', 'diff-drive'], ros: ros('jazzy', [{ name: '/cmd_vel', type: 'geometry_msgs/Twist', direction: 'sub' }, { name: '/odom', type: 'nav_msgs/Odometry', direction: 'pub' }, { name: '/scan', type: 'sensor_msgs/LaserScan', direction: 'pub' }]), resources: { cpus: 4, memory_mb: 8192, vram_mb: 4000 }, runtime: { image: 'sim-desktop:0.4', profile: 'selkies', gpu: true } },
  { id: 'gazebo-sensors-demo', name: 'Gazebo Sensors Demo', description: 'Cámara, IMU y LiDAR simulados.', tags: ['gazebo', 'ros2-jazzy', 'sensors'], ros: ros('jazzy', [{ name: '/camera/image', type: 'sensor_msgs/Image', direction: 'pub' }, { name: '/imu', type: 'sensor_msgs/Imu', direction: 'pub' }]), resources: { cpus: 4, memory_mb: 8192, vram_mb: 4000 }, runtime: { image: 'sim-desktop:0.4', profile: 'selkies', gpu: true } },
  { id: 'gazebo-shapes', name: 'Gazebo Shapes', description: 'Escena básica de formas.', tags: ['gazebo', 'ros2-jazzy'], ros: ros('jazzy', [{ name: '/clock', type: 'rosgraph_msgs/Clock', direction: 'pub' }]), resources: { cpus: 2, memory_mb: 4096, vram_mb: 2000 }, runtime: { image: 'sim-desktop:0.4', profile: 'selkies', gpu: true } },
  { id: 'unitree-g1-table', name: 'Unitree G1 · Mesa', description: 'Humanoide G1 manipulando sobre mesa.', tags: ['gazebo', 'ros2-jazzy', 'humanoid', 'unitree'], ros: ros('jazzy', [{ name: '/joint_states', type: 'sensor_msgs/JointState', direction: 'pub' }, { name: '/g1/cmd', type: 'unitree_msgs/LowCmd', direction: 'sub' }]), resources: { cpus: 8, memory_mb: 16384, vram_mb: 8000 }, runtime: { image: 'sim-desktop:0.4', profile: 'selkies', gpu: true } },
  { id: 'unitree-go2-park', name: 'Unitree Go2 · Parque', description: 'Cuadrúpedo Go2 en entorno exterior.', tags: ['gazebo', 'ros2-jazzy', 'quadruped', 'unitree'], ros: ros('jazzy', [{ name: '/go2/cmd_vel', type: 'geometry_msgs/Twist', direction: 'sub' }, { name: '/go2/pose', type: 'geometry_msgs/PoseStamped', direction: 'pub' }]), resources: { cpus: 8, memory_mb: 16384, vram_mb: 8000 }, runtime: { image: 'sim-desktop:0.4', profile: 'selkies', gpu: true } },
  ...[['geo-workbench', 'Geo Workbench', 'QGIS + GDAL + Jupyter listos para usar.', ['geo', 'qgis', 'gdal', 'jupyter']],
      ['geo-landuse-eurosat', 'Geo Land Use · EuroSAT', 'Clasificación de usos del suelo con PyTorch.', ['geo', 'pytorch', 'eurosat', 'jupyter']],
      ['geo-timeseries', 'Geo Time Series', 'Series temporales de observación de la Tierra.', ['geo', 'gdal', 'jupyter', 'timeseries']],
      ['geo-yolo-detection', 'Geo YOLO Detection', 'Detección de objetos en imágenes satelitales.', ['geo', 'pytorch', 'yolo', 'qgis']]]
    .map(([id, name, description, tags]) => ({ id, name, description, tags, ros: null, resources: { cpus: 4, memory_mb: 8192, vram_mb: 4000 }, runtime: { image: 'geo-desktop:0.1', profile: 'selkies', gpu: true } })),
]

export const demoSession = (env) => ({
  id: 'sess_demo_7f3a', user_id: 'demo', environment_id: env.id, status: 'running',
  ros: env.ros ? { distro: env.ros.distro, domain_id: 42 } : null,
  connections: env.ros ? { zenoh: { endpoint: 'tcp/zenoh.demo-cloud.example:7447' }, tunnel: { hostname: 'sim-7f3a.demo-cloud.example' } } : null,
  workspace: { used_mb: 1840, quota_mb: 5120 },
})

export const demoEvents = () => [
  'session.running', 'ros.bridge.ready', 'zenoh.peer.connected', 'gpu.allocated', 'session.starting', 'queue.admitted',
].map((type, i) => ({ type, ts: Date.now() / 1000 - i * 23, user_id: 'demo', message: `${type} (sess_demo_7f3a)` }))

export const demoUsage = { gpu_hours: 12.4, cpu_hours: 38.1, sessions: 9 }
export const demoHistory = [
  { id: 'sess_a91c', environment_id: 'unitree-go2-park', status: 'stopped', created_at: '2026-12-10 10:02', duration_minutes: 47 },
  { id: 'sess_b20d', environment_id: 'geo-yolo-detection', status: 'expired', created_at: '2026-12-09 16:30', duration_minutes: 30 },
  { id: 'sess_c55e', environment_id: 'gazebo-diff-drive', status: 'failed', created_at: '2026-12-08 09:11', duration_minutes: 2 },
]
