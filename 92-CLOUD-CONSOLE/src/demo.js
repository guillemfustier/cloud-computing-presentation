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

// Entrenamiento del G1 (Modo Demo): curva real medida con 8 actores en un portátil
// ([pasos, segundos, éxito, recompensa, pasos/s, actores]); avanza ~8 iteraciones por segundo de reloj
const CURVE = [[19456, 2, 0.0, -70.2, 8342, 8], [87040, 10, 0.009, -62.1, 8585, 8], [156672, 19, 0.0, -58.2, 8515, 8], [223232, 27, 0.009, -55.6, 8151, 8], [295936, 36, 0.0, -52.3, 8976, 8], [364544, 44, 0.0, -49.2, 8849, 8], [435200, 53, 0.016, -45.7, 8512, 8], [503808, 62, 0.0, -42.4, 8052, 8], [571392, 70, 0.009, -40.2, 8085, 8], [915456, 90, 0.018, -36.9, 9976, 8], [988160, 99, 0.0, -36.1, 8190, 8], [1055744, 107, 0.0, -32.9, 8450, 8], [1125376, 116, 0.037, -31.6, 8070, 8], [1195008, 125, 0.016, -29.7, 6538, 8], [1267712, 134, 0.015, -27.8, 8340, 8], [1336320, 143, 0.009, -26.6, 7895, 8], [1402880, 153, 0.036, -25.0, 6315, 8], [1473536, 163, 0.041, -22.8, 8674, 8], [1540096, 170, 0.027, -21.5, 8135, 8], [1608704, 179, 0.018, -19.1, 7474, 8], [1677312, 190, 0.056, -18.6, 6973, 8], [1747968, 200, 0.06, -16.5, 7419, 8], [1815552, 209, 0.055, -13.7, 7192, 8], [1885184, 218, 0.066, -11.6, 8972, 8], [1953792, 226, 0.099, -9.4, 9121, 8], [2022400, 234, 0.089, -7.2, 9256, 8], [2091008, 242, 0.145, -3.4, 8822, 8], [2161664, 250, 0.147, -0.1, 8757, 8], [2229248, 257, 0.176, 3.4, 8197, 8], [2301952, 265, 0.266, 6.0, 8810, 8], [2369536, 273, 0.211, 10.8, 8834, 8], [2439168, 281, 0.285, 10.5, 9125, 8], [2504704, 288, 0.312, 12.2, 8910, 8], [2573312, 296, 0.382, 16.4, 9234, 8], [2639872, 303, 0.375, 21.0, 8769, 8], [2710528, 311, 0.415, 23.5, 9296, 8], [2781184, 319, 0.504, 23.3, 9346, 8], [2848768, 326, 0.492, 25.4, 9664, 8], [2916352, 334, 0.463, 25.6, 9391, 8], [2987008, 342, 0.448, 28.7, 9452, 8], [3058688, 349, 0.555, 31.4, 9288, 8], [3125248, 357, 0.431, 33.8, 9352, 8], [3192832, 364, 0.577, 31.7, 9270, 8], [3262464, 372, 0.537, 33.4, 9342, 8], [3330048, 379, 0.53, 33.3, 8883, 8], [3398656, 387, 0.574, 35.7, 9726, 8], [3467264, 394, 0.593, 37.2, 9205, 8], [3503104, 398, 0.651, 36.8, 8650, 8]]
export const demoTrainingEnv = {
  id: 'g1-reach-training', name: 'Training: G1 reaches a target', kind: 'training',
  description: 'A Unitree G1 learns with PPO to reach random points with its right hand. Distributed: one learner and up to 8 actors.',
  resources: { cpus: 1, memory_mb: 1024, vram_mb: 0 },
  training: { algorithm: 'PPO', learner: { cpus: 4, memory_mb: 3072, vram_mb: 0 }, default_actors: 4, max_actors: 8, default_steps: 3000000, max_steps: 10000000 },
}
export function demoTraining(startedAt, actors) {
  const shown = Math.min(CURVE.length, 1 + Math.floor((Date.now() - startedAt) / 1500))
  const history = CURVE.slice(0, shown).map(([env_steps, wall_s, success_rate, mean_return, steps_per_s]) => ({ env_steps, wall_s, success_rate, mean_return, steps_per_s, actors }))
  const last = history[history.length - 1]
  const done = shown === CURVE.length
  return {
    id: 1, algorithm: 'PPO', env: demoTrainingEnv.id, steps: 3500000, actors, status: done ? 'completed' : 'running', createdAt: new Date(startedAt).toISOString(),
    job: {
      status: done ? 'completed' : 'running', actors, total_steps: 3500000,
      sessions: { learner: done ? 'stopped' : 'running', actors_running: done ? 0 : actors, actors_starting: 0 },
      progress: { ...last, version: shown * 4, wait_s: 1.08, train_s: 0.69 }, history,
      result: done ? { version: 187, episodes: 100, success_rate: 0.9, median_final_distance_m: 0.0298, video: false } : null,
    },
  }
}
