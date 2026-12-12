# Mussel farm with a BlueROV2 Heavy on Stonefish. Started with: sim mejillonera
from pathlib import Path

from launch import LaunchDescription
from launch.actions import Shutdown
from launch_ros.actions import Node

WORLD = Path(__file__).resolve().parent
SENSORS = '/bluerov/stonefish/sensors'
THRUSTERS = '/bluerov/controller/thruster_setpoints_sim'


def generate_launch_description():
    return LaunchDescription([
        Node(
            package='stonefish_ros2', executable='stonefish_simulator',
            namespace='stonefish_ros2', name='stonefish_simulator', output='screen',
            # data, scenario, rate (Hz), window width and height, rendering quality
            arguments=[f'{WORLD}/data', f'{WORLD}/scenarios/bluerov_mejillonera.scn', '50.0', '1280', '720', 'high'],
            prefix='stdbuf -oL',  # show the loading progress in the terminal
            on_exit=Shutdown(),  # closing the window stops the helper nodes too
        ),
        Node(
            package='bluerov_sim_nodes', executable='dvl_to_twist_node', output='screen',
            parameters=[{'input_topic': f'{SENSORS}/dvl_sim', 'output_topic': f'{SENSORS}/dvl'}],
        ),
        Node(
            package='bluerov_sim_nodes', executable='battery_status_simulated', output='screen',
            parameters=[{'battery_topic': f'{SENSORS}/battery', 'thruster_topics': [THRUSTERS], 'battery_frame_id': 'bluerov/battery'}],
        ),
        Node(
            package='bluerov_sim_nodes', executable='leak_sensors_simulated', output='screen',
            parameters=[{'leak_topic': f'{SENSORS}/leak', 'sensor_frames': ['bluerov/main_cylinder', 'bluerov/battery_cylinder'], 'leak_detected': [False, False]}],
        ),
        Node(
            package='bluerov_sim_nodes', executable='rov_teleop.py', output='screen',
            parameters=[{'thruster_topic': THRUSTERS}],
        ),
    ])
