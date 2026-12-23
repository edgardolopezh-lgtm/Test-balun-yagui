import streamlit as st
import plotly.graph_objects as go
import paho.mqtt.client as mqtt
import numpy as np
import json
import time
import threading
from collections import deque

# ================= CONFIGURACIÓN DE PÁGINA =================
st.set_page_config(
    page_title="Monitor RF CSI 2.4 GHz | Tesis",
    page_icon="📡",
    layout="wide"
)

BROKER_IP = "127.0.0.1"
BROKER_PORT = 1883
TOPICO_SUB = "tesis/csi/#"

INDICES_UTILES = list(range(36, 64)) + list(range(1, 29))
FRECUENCIAS_MHZ = np.array([(idx - 64 if idx >= 32 else idx) * 0.3125 for idx in INDICES_UTILES])

# ================= ALMACÉN COMPARTIDO (THREAD-SAFE) =================
@st.cache_resource
def iniciar_receptor_mqtt():
    estado = {
        "conectado": False,
        "lock": threading.Lock(),
        "con_balun": {
            "hist_rssi": deque(maxlen=150),
            "hist_ts": deque(maxlen=150),
            "ultimo_pdb": None,
            "ultimo_rssi": None,
            "pkts_seg": 0,
            "ref_copol_pdb": None,
            "ref_copol_rssi": None,
        },
        "sin_balun": {
            "hist_rssi": deque(maxlen=150),
            "hist_ts": deque(maxlen=150),
            "ultimo_pdb": None,
            "ultimo_rssi": None,
            "pkts_seg": 0,
            "ref_copol_pdb": None,
            "ref_copol_rssi": None,
        }
    }

    def on_connect(client, userdata, flags, reason_code, properties):
        estado["conectado"] = True
        client.subscribe(TOPICO_SUB)

    def on_message(client, userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8"))
            nodo = data.get("nodo")
            if nodo in ("con_balun", "sin_balun"):
                with estado["lock"]:
                    n_dict = estado[nodo]
                    n_dict["ultimo_pdb"] = np.array(data["pdb"], dtype=float)
                    n_dict["ultimo_rssi"] = float(data["rssi"])
                    n_dict["pkts_seg"] = int(data["pkts"]) * 10
                    n_dict["hist_rssi"].append(float(data["rssi"]))
                    n_dict["hist_ts"].append(time.strftime("%H:%M:%S"))
        except Exception:
            pass

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = on_connect
    client.on_message = on_message
    try:
        client.connect_async(BROKER_IP, BROKER_PORT, 60)
        client.loop_start()
    except Exception as e:
        st.error(f"No se pudo conectar al broker MQTT en {BROKER_IP}:{BROKER_PORT} -> {e}")

    return estado

estado = iniciar_receptor_mqtt()

# ================= INTERFAZ DE USUARIO =================
st.title("📡 Caracterización de Despolarización Multicamino (2.437 GHz | Canal 6)")
st.caption("Comparación en tiempo real: Antena Yagi 18-el CON Balun 4:1 + Bazooka vs. SIN Balun")

with st.sidebar:
    st.header("⚙️ Control Experimental")
    if estado["conectado"]:
        st.success(f"Broker MQTT Conectado ({BROKER_IP}:{BROKER_PORT})")
    else:
        st.warning("Esperando conexión con Mosquitto...")

    st.markdown("---")
    st.subheader("🎯 Calibración Co-Polarizada (0°)")
    st.write("Con ambas antenas alineadas a **0°**, presiona el botón para fijar la línea base y medir el **XPD en vivo** al rotar a **90°**:")

    if st.button("📌 Fijar Referencia Co-pol (0°)", use_container_width=True):
        with estado["lock"]:
            for k in ("con_balun", "sin_balun"):
                if estado[k]["ultimo_pdb"] is not None:
                    estado[k]["ref_copol_pdb"] = estado[k]["ultimo_pdb"].copy()
                    estado[k]["ref_copol_rssi"] = estado[k]["ultimo_rssi"]
        st.toast("Referencia 0° guardada. ¡Ahora gira las antenas a 90°!", icon="✅")

    if st.button("🗑️ Limpiar Referencia", use_container_width=True):
        with estado["lock"]:
            for k in ("con_balun", "sin_balun"):
                estado[k]["ref_copol_pdb"] = None
                estado[k]["ref_copol_rssi"] = None

    st.markdown("---")
    refresco_ms = st.slider("Intervalo de refresco (ms)", 150, 1000, 250, 50)
    pausar = st.checkbox("⏸️ Pausar actualización (congelar gráfica)")

# Copiar snapshot seguro para renderizar
with estado["lock"]:
    cb = {k: (v.copy() if isinstance(v, (np.ndarray, deque)) else v) for k, v in estado["con_balun"].items()}
    sb = {k: (v.copy() if isinstance(v, (np.ndarray, deque)) else v) for k, v in estado["sin_balun"].items()}

# ================= FILA 1: TARJETAS KPI =================
col1, col2, col3, col4 = st.columns(4)

rssi_cb = cb["ultimo_rssi"]
rssi_sb = sb["ultimo_rssi"]

col1.metric(
    "RSSI — Yagi CON Balun",
    f"{rssi_cb:.2f} dBm" if rssi_cb is not None else "Sin señal",
    delta=f"{(rssi_cb - rssi_sb):+.2f} dB vs Sin Balun" if (rssi_cb is not None and rssi_sb is not None) else None
)

col2.metric(
    "RSSI — Yagi SIN Balun",
    f"{rssi_sb:.2f} dBm" if rssi_sb is not None else "Sin señal"
)

xpd_cb = (cb["ref_copol_rssi"] - rssi_cb) if (cb["ref_copol_rssi"] is not None and rssi_cb is not None) else None
xpd_sb = (sb["ref_copol_rssi"] - rssi_sb) if (sb["ref_copol_rssi"] is not None and rssi_sb is not None) else None

col3.metric(
    "XPD Vivo — CON Balun",
    f"{xpd_cb:.2f} dB" if xpd_cb is not None else "Fijar 0° primero",
    delta=f"{(xpd_cb - xpd_sb):+.2f} dB aislamiento" if (xpd_cb is not None and xpd_sb is not None) else None
)

col4.metric(
    "XPD Vivo — SIN Balun",
    f"{xpd_sb:.2f} dB" if xpd_sb is not None else "Fijar 0° primero"
)

# ================= FILA 2: GRÁFICAS EN VIVO =================
g1, g2 = st.columns([1.3, 1.0])

with g1:
    fig_spec = go.Figure()
    if cb["ultimo_pdb"] is not None:
        fig_spec.add_trace(go.Scatter(
            x=FRECUENCIAS_MHZ, y=cb["ultimo_pdb"],
            mode="lines+markers", name="CON Balun + Bazooka (Actual)",
            line=dict(color="#1f77b4", width=3), marker=dict(size=5)
        ))
    if sb["ultimo_pdb"] is not None:
        fig_spec.add_trace(go.Scatter(
            x=FRECUENCIAS_MHZ, y=sb["ultimo_pdb"],
            mode="lines+markers", name="SIN Balun (Actual)",
            line=dict(color="#ff7f0e", width=3), marker=dict(size=5)
        ))
    if cb["ref_copol_pdb"] is not None:
        fig_spec.add_trace(go.Scatter(
            x=FRECUENCIAS_MHZ, y=cb["ref_copol_pdb"],
            mode="lines", name="Ref 0° (CON Balun)",
            line=dict(color="#1f77b4", width=1.5, dash="dash")
        ))
    if sb["ref_copol_pdb"] is not None:
        fig_spec.add_trace(go.Scatter(
            x=FRECUENCIAS_MHZ, y=sb["ref_copol_pdb"],
            mode="lines", name="Ref 0° (SIN Balun)",
            line=dict(color="#ff7f0e", width=1.5, dash="dash")
        ))

    fig_spec.update_layout(
        title="Respuesta en Frecuencia CSI (56 Subportadoras | Canal 6)",
        xaxis_title="Desplazamiento respecto a 2.437 GHz (MHz)",
        yaxis_title="Potencia Calibrada (dB)",
        yaxis=dict(range=[-85, -25]),
        height=430,
        margin=dict(l=20, r=20, t=45, b=20),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    st.plotly_chart(fig_spec, use_container_width=True)

with g2:
    fig_time = go.Figure()
    if len(cb["hist_rssi"]) > 0:
        fig_time.add_trace(go.Scatter(
            y=list(cb["hist_rssi"]), mode="lines",
            name="CON Balun (dBm)", line=dict(color="#1f77b4", width=2.5)
        ))
    if len(sb["hist_rssi"]) > 0:
        fig_time.add_trace(go.Scatter(
            y=list(sb["hist_rssi"]), mode="lines",
            name="SIN Balun (dBm)", line=dict(color="#ff7f0e", width=2.5)
        ))

    fig_time.update_layout(
        title="Evolución Temporal del RSSI (Últimos 15 s)",
        xaxis_title="Muestras (10 Hz)",
        yaxis_title="RSSI (dBm)",
        yaxis=dict(range=[-85, -25]),
        height=430,
        margin=dict(l=20, r=20, t=45, b=20),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    st.plotly_chart(fig_time, use_container_width=True)

# ================= FILA 3: XPD POR SUBPORTADORA (SI HAY REFERENCIA) =================
if cb["ref_copol_pdb"] is not None and cb["ultimo_pdb"] is not None:
    fig_xpd = go.Figure()
    xpd_freq_cb = cb["ref_copol_pdb"] - cb["ultimo_pdb"]
    fig_xpd.add_trace(go.Scatter(
        x=FRECUENCIAS_MHZ, y=xpd_freq_cb,
        mode="lines+markers", name="XPD CON Balun (dB)",
        line=dict(color="#2ca02c", width=2.5)
    ))
    if sb["ref_copol_pdb"] is not None and sb["ultimo_pdb"] is not None:
        xpd_freq_sb = sb["ref_copol_pdb"] - sb["ultimo_pdb"]
        fig_xpd.add_trace(go.Scatter(
            x=FRECUENCIAS_MHZ, y=xpd_freq_sb,
            mode="lines+markers", name="XPD SIN Balun (dB)",
            line=dict(color="#d62728", width=2.5)
        ))
    fig_xpd.update_layout(
        title="Discriminación de Polarización Cruzada (XPD) por Subportadora en Vivo",
        xaxis_title="Desplazamiento respecto a 2.437 GHz (MHz)",
        yaxis_title="XPD (dB)",
        height=320,
        margin=dict(l=20, r=20, t=45, b=20)
    )
    st.plotly_chart(fig_xpd, use_container_width=True)

if not pausar:
    time.sleep(refresco_ms / 1000.0)
    st.rerun()