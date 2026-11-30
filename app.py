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

# --- CARGA DE MERCADOS (SPOT Y FUTUROS) DESDE OKX ---
@st.cache_data(ttl=3600)
def obtener_mercados_okx(demo: bool) -> list[dict]:
    exchange = ccxt.okx({"enableRateLimit": True})
    if demo:
        exchange.set_sandbox_mode(True)
    markets = exchange.load_markets()

    lista = []
    for symbol, m in markets.items():
        if not m.get("active", True):
            continue
        m_type = m.get("type")  # 'spot', 'swap', 'future'
        if m_type == "spot":
            etiqueta_tipo = "SPOT"
        elif m_type in ("swap", "future"):
            etiqueta_tipo = "FUTURO"
        else:
            continue

        lista.append({
            "symbol": symbol,
            "base": m.get("base", ""),
            "quote": m.get("quote", ""),
            "tipo": etiqueta_tipo,
            "display": f"[{etiqueta_tipo}] {symbol}"
        })

    # Priorizar pares USDT y ordenar alfabéticamente
    lista.sort(key=lambda x: (0 if x["quote"] == "USDT" else 1, x["symbol"]))
    return lista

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

    # Intentar mantener ETH/USDT:USDT por defecto si está disponible y no hay búsqueda activa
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

# Si cambia el par seleccionado, reiniciar señal previa y referencia temporal
if st.session_state.get("par_activo") != par_futuro:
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

# --- DESCARGA DE VELAS DESDE OKX ---
def cargar_velas_okx(symbol: str, timeframe: str, limit: int, demo: bool) -> pd.DataFrame:
    exchange = ccxt.okx({
        "enableRateLimit": True,
    })
    if demo:
        exchange.set_sandbox_mode(True)

    ohlcv = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    df = pd.DataFrame(ohlcv, columns=["timestamp", "Open", "High", "Low", "Close", "Volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
    df.set_index("timestamp", inplace=True)
    return df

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

# --- SEÑALES ANTI-RUIDO ---
separacion_emas = (df["EMA_Fast"] - df["EMA_Slow"]).abs()
hay_separacion = separacion_emas >= (df["ATR"] * separacion_min_atr)

df["Long_Signal"] = (
    (df["EMA_Fast"] > df["EMA_Slow"]) &
    (df["EMA_Fast"].shift(1) <= df["EMA_Slow"].shift(1)) &
    (df["Close"] > df["EMA_Fast"]) &
    (df["RSI"] > rsi_umbral_long) &
    hay_separacion
)

df["Short_Signal"] = (
    (df["EMA_Fast"] < df["EMA_Slow"]) &
    (df["EMA_Fast"].shift(1) >= df["EMA_Slow"].shift(1)) &
    (df["Close"] < df["EMA_Fast"]) &
    (df["RSI"] < rsi_umbral_short) &
    hay_separacion
)

# --- LÓGICA DE DETECCIÓN EN VIVO Y PARADA AUTOMÁTICA ---
riesgo_max_usdt = capital_usdt * (riesgo_pct / 100.0)
tiempo_restante = timedelta(minutes=duracion_max_min)

if st.session_state.monitoreando:
    if st.session_state.timestamp_referencia is None:
        idx_ref = -2 if evaluar_vela_actual else -1
        st.session_state.timestamp_referencia = df.index[idx_ref]

    tiempo_transcurrido = datetime.now() - st.session_state.inicio_monitoreo
    tiempo_restante = timedelta(minutes=duracion_max_min) - tiempo_transcurrido

    if tiempo_restante.total_seconds() <= 0:
        st.session_state.monitoreando = False
        st.warning(f"⌛ Tiempo límite de {duracion_max_min} minutos cumplido sin nuevas señales. El monitor se ha detenido.")
    else:
        df_evaluar = df if evaluar_vela_actual else df.iloc[:-1]
        velas_nuevas = df_evaluar[df_evaluar.index > st.session_state.timestamp_referencia]
        senales_nuevas = velas_nuevas[velas_nuevas["Long_Signal"] | velas_nuevas["Short_Signal"]]

        if not senales_nuevas.empty:
            ultima_nueva = senales_nuevas.iloc[-1]
            ts_senal = senales_nuevas.index[-1]
            es_long = bool(ultima_nueva["Long_Signal"])
            entrada = float(ultima_nueva["Close"])
            distancia_sl = float(ultima_nueva["ATR"] * mult_sl)
            sl = entrada - distancia_sl if es_long else entrada + distancia_sl
            tp = entrada + (distancia_sl * ratio_tp) if es_long else entrada - (distancia_sl * ratio_tp)
            tam_unidad = riesgo_max_usdt / distancia_sl if distancia_sl > 0 else 0.0

            st.session_state.senal_detectada = {
                "tipo": "LONG (SUBIDA) 🚀" if es_long else "SHORT (BAJADA) 🔻",
                "es_long": es_long,
                "fecha": ts_senal.strftime("%Y-%m-%d %H:%M"),
                "entrada": round(entrada, 4),
                "sl": round(sl, 4),
                "tp": round(tp, 4),
                "tam_unidad": round(tam_unidad, 4),
                "hora_aviso": datetime.now().strftime("%H:%M:%S")
            }
            st.session_state.monitoreando = False
            st.rerun()

# --- BANNER DE ESTADO DEL MONITOR ---
if st.session_state.senal_detectada is not None:
    s = st.session_state.senal_detectada
    mensaje = (
        f"### 🔔 ¡SEÑAL DETECTADA Y MONITOR DETENIDO! ({s['hora_aviso']})\n"
        f"**Par:** `{par_futuro}` | **Dirección:** {s['tipo']} | **Vela:** `{s['fecha']}`\n\n"
        f"- **Precio Entrada:** `{s['entrada']} USDT`\n"
        f"- **Stop Loss:** `{s['sl']} USDT`\n"
        f"- **Take Profit:** `{s['tp']} USDT`\n"
        f"- **Tamaño sugerido:** `{s['tam_unidad']} unidades de moneda base`"
    )
    if s["es_long"]:
        st.success(mensaje)
    else:
        st.error(mensaje)

elif st.session_state.monitoreando:
    mins_rest = int(tiempo_restante.total_seconds() // 60)
    segs_rest = int(tiempo_restante.total_seconds() % 60)
    st.info(
        f"📡 **Monitoreando {par_futuro} ({temporalidad}) en vivo...** "
        f"Precio actual: `{df['Close'].iloc[-1]:.4f} USDT` | "
        f"Tiempo restante: `{mins_rest}m {segs_rest}s` | "
        f"Próxima revisión en `{intervalo_seg}s`."
    )
else:
    st.caption(f"⏸️ Monitor en pausa para **{par_futuro}**. Presiona **▶️ Iniciar** en la barra lateral para vigilar señales durante 1 hora.")

# --- BACKTESTING RÁPIDO (TP VS SL EN VELAS FUTURAS) ---
resultados = []
indices_senales = np.where(df["Long_Signal"] | df["Short_Signal"])[0]
for idx in indices_senales:
    if idx >= len(df) - 1:
        continue
    fila = df.iloc[idx]
    atr_val = fila["ATR"]
    if pd.isna(atr_val) or atr_val <= 0:
        continue

    es_long = bool(fila["Long_Signal"])
    entrada = float(fila["Close"])
    distancia_sl = float(atr_val * mult_sl)
    if distancia_sl <= 0:
        continue

    sl = entrada - distancia_sl if es_long else entrada + distancia_sl
    tp = entrada + (distancia_sl * ratio_tp) if es_long else entrada - (distancia_sl * ratio_tp)

    tamano_unidad = riesgo_max_usdt / distancia_sl
    nocional_usdt = tamano_unidad * entrada
    costo_comision = nocional_usdt * (comision_pct / 100.0)

    desenlace = "Abierta / Sin resolver"
    pnl_neto = 0.0

    for j in range(idx + 1, len(df)):
        vela_fut = df.iloc[j]
        if es_long:
            if vela_fut["Low"] <= sl:
                desenlace = "SL"
                pnl_neto = -riesgo_max_usdt - costo_comision
                break
            if vela_fut["High"] >= tp:
                desenlace = "TP"
                pnl_neto = (riesgo_max_usdt * ratio_tp) - costo_comision
                break
        else:
            if vela_fut["High"] >= sl:
                desenlace = "SL"
                pnl_neto = -riesgo_max_usdt - costo_comision
                break
            if vela_fut["Low"] <= tp:
                desenlace = "TP"
                pnl_neto = (riesgo_max_usdt * ratio_tp) - costo_comision
                break

    resultados.append({
        "Fecha": df.index[idx].strftime("%Y-%m-%d %H:%M"),
        "Tipo": "LONG" if es_long else "SHORT",
        "Entrada": round(entrada, 4),
        "SL": round(sl, 4),
        "TP": round(tp, 4),
        "Tam_Base": round(tamano_unidad, 4),
        "Nocional_USDT": round(nocional_usdt, 2),
        "Resultado": desenlace,
        "PnL_Neto_USDT": round(pnl_neto, 2),
    })

df_bt = pd.DataFrame(resultados)

# --- GRÁFICO PRINCIPAL ---
fig = go.Figure()
fig.add_trace(go.Candlestick(
    x=df.index, open=df["Open"], high=df["High"],
    low=df["Low"], close=df["Close"], name=par_futuro
))
fig.add_trace(go.Scatter(
    x=df.index, y=df["EMA_Fast"],
    line=dict(color="#00E676", width=1.5), name=f"EMA {ema_rapida}"
))
fig.add_trace(go.Scatter(
    x=df.index, y=df["EMA_Slow"],
    line=dict(color="#FF5252", width=1.5), name=f"EMA {ema_lenta}"
))

longs = df[df["Long_Signal"]]
fig.add_trace(go.Scatter(
    x=longs.index, y=longs["Low"] * 0.998,
    mode="markers+text", text=["LONG"] * len(longs), textposition="bottom center",
    marker=dict(symbol="triangle-up", size=13, color="#00E676"), name="LONG"
))

shorts = df[df["Short_Signal"]]
fig.add_trace(go.Scatter(
    x=shorts.index, y=shorts["High"] * 1.002,
    mode="markers+text", text=["SHORT"] * len(shorts), textposition="top center",
    marker=dict(symbol="triangle-down", size=13, color="#FF5252"), name="SHORT"
))

fig.update_layout(
    template="plotly_dark",
    xaxis_rangeslider_visible=False,
    height=540,
    margin=dict(l=20, r=20, t=30, b=20)
)
st.plotly_chart(fig, use_container_width=True)

# --- RESUMEN DE BACKTEST Y GESTIÓN DE RIESGO ---
st.subheader("🧪 Resumen de Backtesting y Gestión de Riesgo")
if not df_bt.empty:
    cerradas = df_bt[df_bt["Resultado"].isin(["TP", "SL"])]
    ganadoras = (cerradas["Resultado"] == "TP").sum()
    perdedoras = (cerradas["Resultado"] == "SL").sum()
    total_cerradas = len(cerradas)
    win_rate = (ganadoras / total_cerradas * 100) if total_cerradas > 0 else 0.0
    pnl_total = df_bt["PnL_Neto_USDT"].sum()

    bruto_ganado = cerradas[cerradas["PnL_Neto_USDT"] > 0]["PnL_Neto_USDT"].sum()
    bruto_perdido = abs(cerradas[cerradas["PnL_Neto_USDT"] < 0]["PnL_Neto_USDT"].sum())
    profit_factor = (bruto_ganado / bruto_perdido) if bruto_perdido > 0 else float("inf")

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Operaciones Cerradas", f"{total_cerradas} ({ganadoras} TP / {perdedoras} SL)")
    m2.metric("Win Rate", f"{win_rate:.1f}%")
    m3.metric("PnL Neto Estimado", f"{pnl_total:+.2f} USDT")
    m4.metric("Profit Factor", f"{profit_factor:.2f}" if profit_factor != float("inf") else "∞")
    m5.metric("Riesgo Máx / Trade", f"{riesgo_max_usdt:.2f} USDT")

    ultima_op = df_bt.iloc[-1]
    apalancamiento_implicito = ultima_op["Nocional_USDT"] / capital_usdt if capital_usdt > 0 else 0.0
    st.info(
        f"**Última señal histórica ({ultima_op['Tipo']} en {ultima_op['Fecha']}):** "
        f"Entrada `{ultima_op['Entrada']}` | SL `{ultima_op['SL']}` | TP `{ultima_op['TP']}` — "
        f"**Tamaño sugerido:** `{ultima_op['Tam_Base']} unidades` (`{ultima_op['Nocional_USDT']} USDT` nocionales, "
        f"equivale a `{apalancamiento_implicito:.1f}x` sobre tu capital de `{capital_usdt:.0f} USDT`)."
    )

    st.dataframe(df_bt.tail(15), use_container_width=True)
else:
    st.info("No se generaron señales con los parámetros actuales.")

# --- BUCLE DE REFRESCO AUTOMÁTICO ---
if st.session_state.monitoreando:
    time.sleep(intervalo_seg)
    st.rerun()
