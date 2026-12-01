import rclpy
from rclpy.node import Node
from sensor_msgs.msg import NavSatFix
from geometry_msgs.msg import PoseStamped
import math
from collections import deque
from rclpy.qos import QoSProfile, QoSReliabilityPolicy
import numpy as np


class Gps2LocalMapPose(Node):
    def __init__(self):
        super().__init__('gps_to_local_map_pose')

        # 🔥 Declare parameters (so you can change without editing code)
        self.declare_parameter('origin_lat', 0.0)
        self.declare_parameter('origin_lon', 0.0)
        self.declare_parameter('origin_alt', 0.0)
        # heading is computed over a baseline of at least this many meters of travel, so that
        # it doesn't depend on the fix rate and isn't dominated by RTK position jitter
        self.declare_parameter('heading_baseline', 0.20)
        # history kept for heading computation, seconds. If the robot hasn't traveled
        # heading_baseline in this long, heading holds its last value
        self.declare_parameter('heading_history_sec', 5.0)

        self.origin_lat = self.get_parameter('origin_lat').value
        self.origin_lon = self.get_parameter('origin_lon').value
        self.origin_alt = self.get_parameter('origin_alt').value
        self.heading_baseline = self.get_parameter('heading_baseline').value
        self.heading_history_sec = self.get_parameter('heading_history_sec').value

        self.get_logger().info(
            f"gps_to_local_map_pose: Using FIXED origin: lat={self.origin_lat}, lon={self.origin_lon}, alt={self.origin_alt}"
        )
        self.get_logger().info(
            f"gps_to_local_map_pose: heading_baseline={self.heading_baseline} m, "
            f"heading_history_sec={self.heading_history_sec} s"
        )

        self.history = deque()  # (time_sec, x, y) of recent fixes, oldest first
        self.gps_heading = 0.0
        self.q = self.quaternion_from_euler(0.0, 0.0, 0.0)

        # Subscriber
        # Define a BEST_EFFORT QoS profile for subscriptions
        best_effort_qos = QoSProfile(
            reliability=QoSReliabilityPolicy.BEST_EFFORT,
            depth=10
        )

        self.sub = self.create_subscription(
            NavSatFix,
            'gps/fix',
            self.callback,
            qos_profile=best_effort_qos
        )

        # Publisher
        self.pub = self.create_publisher(
            PoseStamped,
            'map_pose',
            10
        )

    def callback(self, msg):
        lat = msg.latitude
        lon = msg.longitude

        # 🔥 More accurate conversion (use origin latitude)
        lat_rad = math.radians(self.origin_lat)

        meters_per_deg_lat = 110540
        meters_per_deg_lon = 111320 * math.cos(lat_rad)

        dx = (lon - self.origin_lon) * meters_per_deg_lon
        dy = (lat - self.origin_lat) * meters_per_deg_lat
        dz = msg.altitude - self.origin_alt

        pose = PoseStamped()
        pose.header.stamp = self.get_clock().now().to_msg()
        pose.header.frame_id = "map"

        pose.pose.position.x = dx
        pose.pose.position.y = dy
        pose.pose.position.z = dz

        self.update_heading(dx, dy)

        pose.pose.orientation.x = self.q[0]
        pose.pose.orientation.y = self.q[1]
        pose.pose.orientation.z = self.q[2]
        pose.pose.orientation.w = self.q[3]

        self.pub.publish(pose)

    def update_heading(self, x, y):
        """Update heading from the newest past fix at least heading_baseline away.

        Searching back from the newest fix means heading updates on every fix, over the
        shortest baseline that is long enough to swamp position noise.
        """
        now = self.get_clock().now().nanoseconds * 1e-9
        while self.history and now - self.history[0][0] > self.heading_history_sec:
            self.history.popleft()

        for i in range(len(self.history) - 1, -1, -1):
            _, px, py = self.history[i]
            delta_x = x - px
            delta_y = y - py
            if math.hypot(delta_x, delta_y) >= self.heading_baseline:
                self.gps_heading = math.atan2(delta_y, delta_x)  # -pi to +pi from East
                self.q = self.quaternion_from_euler(0.0, 0.0, self.gps_heading)
                # fixes older than the one used are no longer needed
                for _ in range(i):
                    self.history.popleft()
                break

        self.history.append((now, x, y))

    def quaternion_from_euler(self, ai, aj, ak):
        ai /= 2.0
        aj /= 2.0
        ak /= 2.0
        ci = math.cos(ai)
        si = math.sin(ai)
        cj = math.cos(aj)
        sj = math.sin(aj)
        ck = math.cos(ak)
        sk = math.sin(ak)
        cc = ci*ck
        cs = ci*sk
        sc = si*ck
        ss = si*sk

        q = np.empty((4, ))
        q[0] = cj*sc - sj*cs
        q[1] = cj*ss + sj*cc
        q[2] = cj*cs - sj*sc
        q[3] = cj*cc + sj*ss

        return q

def main():
    rclpy.init()
    node = Gps2LocalMapPose()
    rclpy.spin(node)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
