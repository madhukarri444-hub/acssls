import requests
import streamlit as st

def render_wifi_drone_panel():
    st.subheader("Wi-Fi Module Link")
    url = st.text_input("Bridge Status URL", placeholder="https://your-relay.example/api/telemetry")
    stream_url = st.text_input("Camera URL (MJPEG/HLS)", placeholder="http://192.168.4.1/stream")

    col1, col2 = st.columns(2)
    poll = col1.button("Fetch Telemetry")
    clear = col2.button("Disconnect")

    if clear:
        st.session_state.pop("drone_telemetry", None)
        st.info("Disconnected.")

    if poll and url:
        try:
            resp = requests.get(url, timeout=4)
            resp.raise_for_status()
            st.session_state["drone_telemetry"] = resp.json()
        except Exception as exc:
            st.error(f"Link check failed: {exc}")

    data = st.session_state.get("drone_telemetry")
    if isinstance(data, dict):
        m1, m2, m3 = st.columns(3)
        m1.metric("Battery", f"{data.get('battery', '--')}%")
        m2.metric("Mode", str(data.get("mode", "UNKNOWN")))
        m3.metric("RSSI", f"{data.get('rssi', '--')} dBm")

    if stream_url.startswith(("http://", "https://")):
        st.caption("Camera preview (requires browser reachability and compatible stream format):")
        st.markdown(f'<img src="{stream_url}" style="max-width:100%;border-radius:8px;" />', unsafe_allow_html=True)
