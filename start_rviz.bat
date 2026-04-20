@echo off
cd /d "%~dp0"
echo Starting WSL2 RViz2...
echo Mode: %1
set RVIZ_CFG=/home/bbds/rviz_config/nav2.rviz
if "%1"=="" (
    wsl -d Ubuntu-22.04 -- bash -c "export LIBGL_ALWAYS_SOFTWARE=1 && export ROS_DOMAIN_ID=30 && source /opt/ros/humble/setup.bash && rviz2 -d %RVIZ_CFG%"
) else if "%1"=="topic" (
    wsl -d Ubuntu-22.04 -- bash -c "export ROS_DOMAIN_ID=30 && source /opt/ros/humble/setup.bash && ros2 topic list"
) else (
    wsl -d Ubuntu-22.04 -- bash -c "export LIBGL_ALWAYS_SOFTWARE=1 && export ROS_DOMAIN_ID=30 && source /opt/ros/humble/setup.bash && rviz2 -d %RVIZ_CFG%"
)
pause
