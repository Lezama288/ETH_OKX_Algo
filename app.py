import streamlit as st
import ccxt
import pandas as pd
import numpy as np
import plotly.graph_objects as go

st.set_page_config(page_title="OKX ETH Futures Algo + Backtest", layout="wide")
st.title("⚡ ETH Futures Algo (OKX) — Señales, Backtest y Riesgo")

# --- BARRA LATERAL ---
st.sidebar.header("⚙️ Mercado OKX")
par_futuro = st.sidebar.text_input("Contrato Perpetuo (CCXT)", value="ETH/USDT:USDT")
temporalidad = st.sidebar.selectbox("Temporalidad", ["5m", "15m", "1h", "4h", "1d"], index=1)
limite_velas = st.sidebar.slider("Cantidad de velas", 150, 1000, 400, 50)
modo_demo = st.sidebar.checkbox("Usar entorno Demo / Sandbox de OKX", value=False)

st.sidebar.subheader("📊 Lógica de Señal (Estilo GainzAlgo V2)")
ema_rapida = st.sidebar.slider("EMA Rápida", 5, 50, 9)
ema_lenta = st.sidebar.slider("EMA Lenta", 20, 200, 21)
rsi_periodo = st.sidebar.slider("Periodo RSI", 7, 21, 14)

st.sidebar.subheader("🛡️ Gestión de Riesgo y Tamaño de Posición")
capital_usdt = st.sidebar.number_input("Capital de trading (USDT)", min_value=50.0, value=1000.0, step=50.0)
riesgo_pct = st.sidebar.slider("Riesgo por operación (%)", 0.25, 5.0, 1.0, 0.25)
atr_periodo = st.sidebar.slider("Periodo ATR", 7, 21, 14)
mult_sl = st.sidebar.slider("Multiplicador Stop Loss (ATR)", 0.5, 4.0, 1.5, 0.1)
ratio_tp = st.sidebar.slider("Ratio Take Profit / SL", 1.0, 5.0, 2.0, 0.2)
comision_pct = st.sidebar.number_input("Comisión estimada ida+vuelta (%)", min_value=0.0, value=0.10, step=0.02)

# --- DESCARGA DE VELAS DESDE OKX ---
@st.cache_data(ttl=60)
def cargar_velas_okx(symbol: str, timeframe: str, limit: int, demo: bool) -> pd.DataFrame:
    exchange = ccxt.okx({
        "enableRateLimit": True,
        "options": {"defaultType": "swap"},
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

# Señales sin repintado (evaluadas al cierre de la vela)
df["Long_Signal"] = (
    (df["EMA_Fast"] > df["EMA_Slow"]) &
    (df["EMA_Fast"].shift(1) <= df["EMA_Slow"].shift(1)) &
    (df["RSI"] > 50)
)
df["Short_Signal"] = (
    (df["EMA_Fast"] < df["EMA_Slow"]) &
    (df["EMA_Fast"].shift(1) >= df["EMA_Slow"].shift(1)) &
    (df["RSI"] < 50)
)

# --- BACKTESTING RÁPIDO (TP VS SL EN VELAS FUTURAS) ---
riesgo_max_usdt = capital_usdt * (riesgo_pct / 100.0)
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

    # Tamaño de posición teórico basado en riesgo en USDT y distancia del SL
    tamano_eth = riesgo_max_usdt / distancia_sl
    nocional_usdt = tamano_eth * entrada
    costo_comision = nocional_usdt * (comision_pct / 100.0)

    desenlace = "Abierta / Sin resolver"
    pnl_neto = 0.0

    for j in range(idx + 1, len(df)):
        vela_fut = df.iloc[j]
        if es_long:
            hit_sl = vela_fut["Low"] <= sl
            hit_tp = vela_fut["High"] >= tp
            # Si ambas ocurren en la misma vela, se asume escenario conservador (SL primero)
            if hit_sl:
                desenlace = "SL"
                pnl_neto = -riesgo_max_usdt - costo_comision
                break
            if hit_tp:
                desenlace = "TP"
                pnl_neto = (riesgo_max_usdt * ratio_tp) - costo_comision
                break
        else:
            hit_sl = vela_fut["High"] >= sl
            hit_tp = vela_fut["Low"] <= tp
            if hit_sl:
                desenlace = "SL"
                pnl_neto = -riesgo_max_usdt - costo_comision
                break
            if hit_tp:
                desenlace = "TP"
                pnl_neto = (riesgo_max_usdt * ratio_tp) - costo_comision
                break

    resultados.append({
        "Fecha": df.index[idx].strftime("%Y-%m-%d %H:%M"),
        "Tipo": "LONG" if es_long else "SHORT",
        "Entrada": round(entrada, 2),
        "SL": round(sl, 2),
        "TP": round(tp, 2),
        "Tam_ETH": round(tamano_eth, 4),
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
    height=560,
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

    # Cálculo de posición para la última señal detectada
    ultima_op = df_bt.iloc[-1]
    apalancamiento_implicito = ultima_op["Nocional_USDT"] / capital_usdt if capital_usdt > 0 else 0.0
    st.info(
        f"**Última señal ({ultima_op['Tipo']} en {ultima_op['Fecha']}):** "
        f"Entrada `{ultima_op['Entrada']}` | SL `{ultima_op['SL']}` | TP `{ultima_op['TP']}` — "
        f"**Tamaño sugerido:** `{ultima_op['Tam_ETH']} ETH` (`{ultima_op['Nocional_USDT']} USDT` nocionales, "
        f"equivale a `{apalancamiento_implicito:.1f}x` sobre tu capital de `{capital_usdt:.0f} USDT`)."
    )

    st.dataframe(df_bt.tail(15), use_container_width=True)
else:
    st.info("No se generaron señales con los parámetros actuales.")
