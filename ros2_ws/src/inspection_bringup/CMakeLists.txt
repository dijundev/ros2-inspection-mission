cmake_minimum_required(VERSION 3.16)
project(inspection_bringup)

find_package(ament_cmake REQUIRED)

install(DIRECTORY launch config urdf worlds rviz missions
  DESTINATION share/${PROJECT_NAME}
)

ament_package()
