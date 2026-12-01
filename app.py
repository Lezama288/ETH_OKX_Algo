import streamlit as st
import ccxt
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import time
from datetime import datetime, timedelta

st.set_page_config(page_title="OKX Crypto Algo + Monitor", layout="wide")
st.title("⚡ OKX Crypto Algo (Spot & Futuros) — Monitor en Vivo y Anti-Ruido")

# --- INICIALIZAR ESTADOS DE SESIÓN ---
if "monitoreando" not in st.session_state:
    st.session_state.monitoreando = False
if "inicio_monitoreo" not in st.session_state:
    st.session_state.inicio_monitoreo = None
if "senal_detectada" not in st.session_state:
    st.session_state.senal_detectada = None
if "timestamp_referencia" not in st.session_state:
    st.session_state.timestamp_referencia = None
if "par_activo" not in st.session_state:
    st.session_state.par_activo = None

# --- CARGA DE MERCADOS (SPOT Y FUTUROS/PERPETUOS) DESDE OKX ---
@st.cache_data(ttl=3600)
def obtener_mercados_okx(demo: bool) -> list[dict]:
    exchange = ccxt.okx({
        "enableRateLimit": True,
        "options": {
            "defaultType": "swap",
        },
    })
    if demo:
        exchange.set_sandbox_mode(True)

    markets = exchange.load_markets(True)

    lista = []
    vistos = set()

    for symbol, m in markets.items():
        if not m.get("active", True):
            continue

        m_type = (m.get("type") or "").lower()
        es_futuro = m_type in ("swap", "future") or bool(m.get("swap")) or bool(m.get("future"))
        es_spot = m_type == "spot" or bool(m.get("spot"))

        if es_futuro:
            etiqueta_tipo = "FUTURO"
        elif es_spot:
            etiqueta_tipo = "SPOT"
        else:
            continue

        clave_unica = f"{etiqueta_tipo}:{symbol}"
        if clave_unica in vistos:
            continue
        vistos.add(clave_unica)

        lista.append({
            "symbol": symbol,
            "base": m.get("base", ""),
            "quote": m.get("quote", ""),
            "tipo": etiqueta_tipo,
            "display": f"[{etiqueta_tipo}] {symbol}",
        })

    lista.sort(key=lambda x: (
        0 if x["quote"] == "USDT" else 1,
        0 if x["tipo"] == "FUTURO" else 1,
        x["symbol"],
    ))
    return lista


# --- DESCARGA DE VELAS DESDE OKX ---
def cargar_velas_okx(symbol: str, timeframe: str, limit: int, demo: bool) -> pd.DataFrame:
    es_derivado = (":USDT" in symbol) or ("-SWAP" in symbol) or ("/USDT:" in symbol)
    exchange = ccxt.okx({
        "enableRateLimit": True,
        "options": {
            "defaultType": "swap" if es_derivado else "spot",
        },
    })
    if demo:
        exchange.set_sandbox_mode(True)

    exchange.load_markets()
    ohlcv = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    df = pd.DataFrame(ohlcv, columns=["timestamp", "Open", "High", "Low", "Close", "Volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
    df.set_index("timestamp", inplace=True)
    return df


# --- BARRA LATERAL ---
st.sidebar.header("⏱️ Control de Monitoreo (1h máx)")
intervalo_seg = st.sidebar.slider("Frecuencia de revisión (segundos)", 10, 120, 20, 5)
duracion_max_min = st.sidebar.number_input("Duración máxima (minutos)", min_value=5, max_value=180, value=60, step=5)
evaluar_vela_actual = st.sidebar.checkbox(
    "Detectar señal en vela en curso (sin esperar cierre)",
    value=False,
    help="Recomendado desactivado para evitar señales falsas antes de que cierre la vela."
)

col_btn1, col_btn2 = st.sidebar.columns(2)
if col_btn1.button("▶️ Iniciar", use_container_width=True, disabled=st.session_state.monitoreando):
    st.session_state.monitoreando = True
    st.session_state.inicio_monitoreo = datetime.now()
    st.session_state.senal_detectada = None
    st.session_state.timestamp_referencia = None
    st.rerun()

if col_btn2.button("⏹️ Detener", use_container_width=True, disabled=not st.session_state.monitoreando):
    st.session_state.monitoreando = False
    st.rerun()

st.sidebar.divider()
st.sidebar.header("🔍 Buscador de Criptos en OKX")
modo_demo = st.sidebar.checkbox("Usar entorno Demo / Sandbox de OKX", value=False)

try:
    mercados_okx = obtener_mercados_okx(modo_demo)
except Exception as e:
    st.sidebar.error(f"No se pudo cargar la lista de mercados: {e}")
    mercados_okx = []

tipo_filtro = st.sidebar.radio(
    "Tipo de mercado",
    ["Todos", "FUTURO", "SPOT"],
    horizontal=True
)
solo_usdt = st.sidebar.checkbox("Mostrar solo pares contra USDT", value=True)
busqueda_cripto = st.sidebar.text_input(
    "Buscar criptomoneda o par",
    placeholder="Ej: BTC, ETH, SOL, DOGE..."
).strip().upper()

filtrados = [
    m for m in mercados_okx
    if (tipo_filtro == "Todos" or m["tipo"] == tipo_filtro)
    and (not solo_usdt or m["quote"] == "USDT")
    and (
        not busqueda_cripto
        or busqueda_cripto in m["symbol"].upper()
        or busqueda_cripto in m["base"].upper()
    )
]

if filtrados:
    opciones_display = [m["display"] for m in filtrados]
    mapa_display_to_symbol = {m["display"]: m["symbol"] for m in filtrados}

    indice_defecto = 0
    if not busqueda_cripto:
        for i, d in enumerate(opciones_display):
            if "ETH/USDT:USDT" in d:
                indice_defecto = i
                break

    seleccion_display = st.sidebar.selectbox(
        f"Resultados encontrados ({len(opciones_display)})",
        options=opciones_display,
        index=indice_defecto
    )
    par_futuro = mapa_display_to_symbol[seleccion_display]
else:
    st.sidebar.warning("Sin coincidencias con ese filtro. Escribe un par manual:")
    par_futuro = st.sidebar.text_input("Par manual (CCXT)", value="ETH/USDT:USDT").strip()

temporalidad = st.sidebar.selectbox("Temporalidad", ["5m", "15m", "1h", "4h", "1d"], index=0)
limite_velas = st.sidebar.slider("Cantidad de velas", 150, 1000, 400, 50)

if st.session_state.par_activo != par_futuro:
    st.session_state.par_activo = par_futuro
    st.session_state.senal_detectada = None
    st.session_state.timestamp_referencia = None

st.sidebar.subheader("📊 Lógica de Señal (Filtro Anti-Ruido)")
ema_rapida = st.sidebar.slider("EMA Rápida", 5, 50, 9)
ema_lenta = st.sidebar.slider("EMA Lenta", 20, 200, 21)
rsi_periodo = st.sidebar.slider("Periodo RSI", 7, 21, 14)
rsi_umbral_long = st.sidebar.slider("RSI mínimo para LONG", 50, 70, 55, 1)
rsi_umbral_short = st.sidebar.slider("RSI máximo para SHORT", 30, 50, 45, 1)
separacion_min_atr = st.sidebar.slider(
    "Separación mínima EMAs (x ATR)",
    0.0, 1.0, 0.15, 0.05,
    help="Filtra cruces muy débiles cuando ambas EMAs están demasiado pegadas."
)

st.sidebar.subheader("🛡️ Gestión de Riesgo y Tamaño de Posición")
capital_usdt = st.sidebar.number_input("Capital de trading (USDT)", min_value=50.0, value=1000.0, step=50.0)
riesgo_pct = st.sidebar.slider("Riesgo por operación (%)", 0.25, 5.0, 1.0, 0.25)
atr_periodo = st.sidebar.slider("Periodo ATR", 7, 21, 14)
mult_sl = st.sidebar.slider("Multiplicador Stop Loss (ATR)", 0.5, 4.0, 1.5, 0.1)
ratio_tp = st.sidebar.slider("Ratio Take Profit / SL", 1.0, 5.0, 2.0, 0.2)
comision_pct = st.sidebar.number_input("Comisión estimada ida+vuelta (%)", min_value=0.0, value=0.10, step=0.02)

try:
    df = cargar_velas_okx(par_futuro.strip(), temporalidad, limite_velas, modo_demo)
except Exception as e:
    st.error(f"Error al consultar OKX para '{par_futuro}': {e}")
    st.session_state.monitoreando = False
    st.stop()

if df.empty or len(df) < max(ema_lenta, atr_periodo, rsi_periodo) + 5:
    st.warning("No hay suficientes velas para calcular los indicadores.")
    st.stop()

# --- INDICADORES TÉCNICOS ---
df["EMA_Fast"] = df["Close"].ewm(span=ema_rapida, adjust=False).mean()
df["EMA_Slow"] = df["Close"].ewm(span=ema_lenta, adjust=False).mean()

tr = pd.concat([
    df["High"] - df["Low"],
    (df["High"] - df["Close"].shift(1)).abs(),
    (df["Low"] - df["Close"].shift(1)).abs(),
], axis=1).max(axis=1)
df["ATR"] = tr.rolling(atr_periodo).mean()

delta = df["Close"].diff()
ganancia = delta.clip(lower=0).rolling(rsi_periodo).mean()
perdida = (-delta.clip(upper=0)).rolling(rsi_periodo).mean()
rs = ganancia / perdida.replace(0, np.nan)
df["RSI"] = 100 - (100 / (1 + rs))

# --- SEÑALES ANTI-RUID
