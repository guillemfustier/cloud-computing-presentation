cmake_minimum_required(VERSION 3.8)
project(bluerov_sim_nodes)

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(std_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(stonefish_ros2 REQUIRED)

foreach(node dvl_to_twist_node battery_status_simulated leak_sensors_simulated)
  add_executable(${node} src/${node}.cpp)
  ament_target_dependencies(${node} rclcpp std_msgs sensor_msgs geometry_msgs stonefish_ros2)
  install(TARGETS ${node} DESTINATION lib/${PROJECT_NAME})
endforeach()

install(PROGRAMS scripts/rov_teleop.py DESTINATION lib/${PROJECT_NAME})

ament_package()
