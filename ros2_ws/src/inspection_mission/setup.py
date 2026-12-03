from glob import glob

from setuptools import find_packages, setup

package_name = "inspection_mission"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test", "test.*"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/config", glob("config/*.json") + glob("config/*.yaml")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="刘迪君",
    maintainer_email="liudijunfo@foxmail.com",
    description="巡检任务执行栈：计划校验 / 终态机 / 串行队列 / 低电量回充 / 断点续跑",
    license="Apache-2.0",
    tests_require=["pytest"],
    entry_points={
        "console_scripts": [
            "mission_manager = inspection_mission.nodes.mission_manager:main",
            "plan_validator = inspection_mission.nodes.plan_validator:main",
            "battery_monitor = inspection_mission.nodes.battery_monitor:main",
            "fake_nav_server = inspection_mission.nodes.fake_nav_server:main",
        ],
    },
)
