"""Launch FusionCore for Mowberry: IMU + wheel odom + ZED-F9P RTK fusion.

Starts:
  - fusioncore_node (lifecycle) with config/fusioncore_mowberry.yaml, brought
    to active automatically (same sequence as fusioncore_ros/fusioncore.launch.py)
  - optional static identity map -> odom transform

publish_tf (default false) controls FusionCore's odom -> base_footprint TF.
linorobot2_bringup always starts robot_localization's ekf_filter_node, which
also publishes odom -> base_footprint. Two publishers of the same TF conflict,
so the default is "shadow mode": FusionCore publishes /fusion/odom only, for
comparison against /odom. Set publish_tf:=true only once the linorobot2 EKF
is no longer running (or has publish_tf: false).

Expects these already running: linorobot2 bringup (/odom/unfiltered,
/imu/data, robot_state_publisher) and the ZED-F9P NavSatFix node (/fix),
e.g. from zedf9p_ntrip.launch.py.

Usage:
  ros2 launch mowberry fusioncore_mowberry.launch.py
  ros2 launch mowberry fusioncore_mowberry.launch.py publish_tf:=true
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument, EmitEvent, OpaqueFunction, RegisterEventHandler,
    TimerAction,
)
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import LifecycleNode, Node
from launch_ros.event_handlers import OnStateTransition
from launch_ros.events.lifecycle import ChangeState
from lifecycle_msgs.msg import Transition


def _make_fusioncore(context, *args, **kwargs):
    config = LaunchConfiguration('fusioncore_config').perform(context)
    publish_tf = LaunchConfiguration('publish_tf').perform(context).lower() == 'true'

    node = LifecycleNode(
        package='fusioncore_ros',
        executable='fusioncore_node',
        name='fusioncore',
        namespace='',
        output='screen',
        parameters=[
            config,
            # The launch file drives the lifecycle transitions below; the node
            # activating itself as well would double-activate.
            {'autostart': False, 'publish.tf': publish_tf},
        ],
    )

    # Let the node spin up and DDS discovery settle, then configure.
    configure = TimerAction(period=2.0, actions=[
        EmitEvent(event=ChangeState(
            lifecycle_node_matcher=lambda a: a is node,
            transition_id=Transition.TRANSITION_CONFIGURE,
        )),
    ])

    # Activate as soon as it reaches inactive.
    activate = RegisterEventHandler(OnStateTransition(
        target_lifecycle_node=node,
        start_state='configuring',
        goal_state='inactive',
        entities=[EmitEvent(event=ChangeState(
            lifecycle_node_matcher=lambda a: a is node,
            transition_id=Transition.TRANSITION_ACTIVATE,
        ))],
    ))

    return [node, configure, activate]


def generate_launch_description():
    pkg = get_package_share_directory('mowberry')

    return LaunchDescription([
        DeclareLaunchArgument(
            'fusioncore_config',
            default_value=os.path.join(pkg, 'config', 'fusioncore_mowberry.yaml'),
            description='FusionCore parameter YAML',
        ),
        DeclareLaunchArgument(
            'publish_tf',
            default_value='false',
            description=('Publish odom -> base_footprint from FusionCore. Leave '
                         'false while the linorobot2 EKF is publishing it.'),
        ),
        DeclareLaunchArgument(
            'publish_map_tf',
            default_value='true',
            description=('Publish a static identity map -> odom. FusionCore '
                         'never publishes map -> odom; its odom frame is already '
                         'anchored to the fixed GPS origin.'),
        ),

        OpaqueFunction(function=_make_fusioncore),

        Node(
            condition=IfCondition(LaunchConfiguration('publish_map_tf')),
            package='tf2_ros',
            executable='static_transform_publisher',
            name='map_to_odom_static',
            output='screen',
            arguments=['--frame-id', 'map', '--child-frame-id', 'odom'],
        ),
    ])
