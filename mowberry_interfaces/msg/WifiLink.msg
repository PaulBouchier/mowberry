# Wifi link status of the Ubiquiti PicoStation on Mowberry, sampled periodically.
# Published by mowberry/wifi_link_monitor. Intended to be bagged to find wifi dropouts.
std_msgs/Header header

# --- Radio, as reported by the PicoStation's airOS status.cgi ---
bool station_reachable   # true if status.cgi was fetched (PicoStation up on ethernet)
bool associated          # true if the PicoStation is associated with an AP
int16 signal_dbm         # received signal strength, dBm (0 when not associated)
int16 rssi               # airOS RSSI value (signal above noise, airOS units)
int16 noise_floor_dbm    # noise floor, dBm
int16 snr_db             # signal_dbm - noise_floor_dbm
float32 ccq              # client connection quality as reported by airOS
float32 tx_rate_mbps     # current TX rate, Mbit/s
float32 rx_rate_mbps     # current RX rate, Mbit/s
string ap_mac            # MAC of the AP the PicoStation is associated with
string essid

# --- End-to-end reachability over the link ---
string ping_host         # host pinged through the wifi link ("" if disabled)
bool ping_ok             # true if ping_host answered
float32 ping_rtt_ms      # round-trip time, ms (-1 if no answer or disabled)
