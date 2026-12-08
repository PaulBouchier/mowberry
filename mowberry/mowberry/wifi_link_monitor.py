"""Monitor the Ubiquiti PicoStation wifi link and publish its status for bagging.

Every `period_sec` the node:
  * reads /status.cgi from the PicoStation's airOS web UI (signal, noise, CCQ,
    rates, associated AP), logging in first if needed, and
  * optionally pings `ping_host` through the wifi link to see whether traffic
    actually gets through,
then publishes one mowberry_interfaces/WifiLink message on `wifi_link`.

Credentials are read from `credentials_file`: line 1 username, line 2 password.
Keep that file out of git and chmod 600.
"""
import http.cookiejar
import json
import os
import re
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node

from mowberry_interfaces.msg import WifiLink


def _num(value, default=0.0):
    """Parse airOS numbers, which may be ints, floats or strings like '65.0' or '2437 MHz'."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r'-?\d+(\.\d+)?', str(value))
    return float(m.group(0)) if m else default


class AirOsClient:
    """Minimal airOS 6.x web client: cookie session + login.cgi + status.cgi."""

    def __init__(self, host, username, password, timeout):
        self.base = f'https://{host}'
        self.username = username
        self.password = password
        self.timeout = timeout
        # airOS 6 serves old TLS with a self-signed cert; relax checks for this LAN-only device.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
        ctx.set_ciphers('DEFAULT:@SECLEVEL=0')
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx),
            urllib.request.HTTPCookieProcessor(self.cookies))

    def _login(self):
        self.cookies.clear()
        # GET first so airOS issues its AIROS_<mac> session cookie.
        self.opener.open(self.base + '/login.cgi', timeout=self.timeout).read()
        boundary = uuid.uuid4().hex
        parts = []
        for name, val in (('uri', '/status.cgi'), ('username', self.username),
                          ('password', self.password)):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; '
                         f'name="{name}"\r\n\r\n{val}\r\n')
        body = (''.join(parts) + f'--{boundary}--\r\n').encode()
        req = urllib.request.Request(
            self.base + '/login.cgi', data=body,
            headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
        self.opener.open(req, timeout=self.timeout).read()

    def status(self):
        """Return the parsed status.cgi JSON, logging in once if the session is missing."""
        for attempt in range(2):
            resp = self.opener.open(self.base + '/status.cgi', timeout=self.timeout)
            data = resp.read()
            if 'login.cgi' not in resp.geturl():
                return json.loads(data.decode(errors='replace'))
            if attempt == 0:
                self._login()
        raise PermissionError('airOS login failed (check credentials)')


class WifiLinkMonitor(Node):

    def __init__(self):
        super().__init__('wifi_link_monitor')
        self.declare_parameter('station_host', '192.168.4.37')
        self.declare_parameter('credentials_file',
                               os.path.expanduser('~/.config/mowberry/picostation_credentials'))
        self.declare_parameter('ping_host', '192.168.4.1')
        self.declare_parameter('period_sec', 5.0)
        self.declare_parameter('http_timeout_sec', 2.0)

        host = self.get_parameter('station_host').value
        cred_file = os.path.expanduser(self.get_parameter('credentials_file').value)
        self.ping_host = self.get_parameter('ping_host').value
        period = float(self.get_parameter('period_sec').value)
        timeout = float(self.get_parameter('http_timeout_sec').value)

        try:
            with open(cred_file) as f:
                lines = f.read().splitlines()
            username, password = lines[0].strip(), lines[1]
        except (OSError, IndexError) as e:
            self.get_logger().error(
                f'Cannot read credentials from {cred_file} (line 1 user, line 2 password): {e}')
            username, password = '', ''
        self.client = AirOsClient(host, username, password, timeout)

        self.pub = self.create_publisher(WifiLink, 'wifi_link', 10)
        self.last_state = None
        self.timer = self.create_timer(period, self.poll)
        self.get_logger().info(
            f'Monitoring PicoStation {host} every {period:.1f}s, ping_host="{self.ping_host}"')

    def _ping(self):
        if not self.ping_host:
            return False, -1.0
        try:
            out = subprocess.run(['ping', '-c', '1', '-W', '1', self.ping_host],
                                 capture_output=True, text=True, timeout=3).stdout
        except (subprocess.TimeoutExpired, OSError):
            return False, -1.0
        m = re.search(r'time[=<]([\d.]+) ms', out)
        return (True, float(m.group(1))) if m else (False, -1.0)

    def poll(self):
        msg = WifiLink()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = 'picostation'
        msg.ping_host = self.ping_host
        msg.ping_rtt_ms = -1.0

        error = ''
        try:
            w = self.client.status().get('wireless', {})
            msg.station_reachable = True
            msg.signal_dbm = int(_num(w.get('signal')))
            msg.rssi = int(_num(w.get('rssi')))
            msg.noise_floor_dbm = int(_num(w.get('noisef')))
            msg.ccq = _num(w.get('ccq'))
            msg.tx_rate_mbps = _num(w.get('txrate'))
            msg.rx_rate_mbps = _num(w.get('rxrate'))
            msg.ap_mac = str(w.get('apmac', ''))
            msg.essid = str(w.get('essid', ''))
            msg.associated = (msg.signal_dbm != 0 and msg.ap_mac.replace(':', '').strip('0') != '')
            if msg.associated:
                msg.snr_db = msg.signal_dbm - msg.noise_floor_dbm
        except PermissionError as e:
            error = str(e)
        except (urllib.error.URLError, OSError, ValueError) as e:
            error = f'PicoStation not reachable: {e}'

        msg.ping_ok, msg.ping_rtt_ms = self._ping()
        if not rclpy.ok():  # shut down (Ctrl-C) while we were blocked in HTTP/ping
            return
        self.pub.publish(msg)

        # Log state changes so dropouts are also visible in the console / rosout.
        state = (msg.station_reachable, msg.associated, msg.ping_ok)
        if state != self.last_state:
            text = (f'reachable={msg.station_reachable} associated={msg.associated} '
                    f'signal={msg.signal_dbm}dBm snr={msg.snr_db}dB '
                    f'ping_ok={msg.ping_ok} rtt={msg.ping_rtt_ms:.1f}ms {error}')
            if all(state):
                self.get_logger().info('Link OK: ' + text)
            else:
                self.get_logger().warn('Link degraded: ' + text)
            self.last_state = state


def main(args=None):
    rclpy.init(args=args)
    node = WifiLinkMonitor()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
