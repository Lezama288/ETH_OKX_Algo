from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd
import requests
import streamlit as st

st.set_page_config(
    page_title="Bot Independiente MA (7/25/99) + MACD — OKX",
    page_icon="🤖",
    layout="wide",
)

st.title("🤖 Bot Escáner Independiente: Cruces MA 7 (vs MA 25 / MA 99) y MACD")
st.markdown(
    "Busca en **OKX** (**Futuros SWAP**, **Spot** o **Ambos**) en **15m, 1h, 4h y 1D** "
    "cuándo **MA 7** cruza (o está a punto de cruzar) a **MA 25** y **MA 99** "
    "**tanto para subir como para bajar**, además de cruces **MACD (12, 26, 9)**."
)

TIMEFRAME_MAP = {
    "15m": "15m",
    "1h": "1H",
    "4h": "4H",
    "1D": "1D",
}


@st.cache_data(ttl=900)
def obtener_pares_okx(
    mercados: tuple[str, ...], quote_ccy: str = "USDT"
) -> list[str]:
  pares = []
  for inst_type in mercados:
    url = f"https://www.okx.com/api/v5/public/instruments?instType={inst_type}"
    try:
      resp = requests.get(url, timeout=8)
      data = resp.json()
      if data.get("code") == "0":
        for item in data.get("data", []):
          if item.get("state") != "live":
            continue
          inst_id = item.get("instId", "")
          q_ccy = item.get("quoteCcy", "")
          es_valido = (
              q_ccy == quote_ccy
              or (inst_type in ("SWAP", "FUTURES") and f"-{quote_ccy}-" in inst_id)
          )
          if es_valido and inst_id:
            pares.append(inst_id)
    except Exception:
      pass
  return sorted(list(set(pares)))


def obtener_velas(
    inst_id: str, bar: str, limit: int = 160
) -> pd.DataFrame | None:
  url = (
      f"https://www.okx.com/api/v5/market/candles?instId={inst_id}"
      f"&bar={bar}&limit={limit}"
  )
  try:
    resp = requests.get(url, timeout=6)
    data = resp.json()
    if data.get("code") == "0" and data.get("data"):
      df = pd.DataFrame(
          data["data"],
          columns=[
              "ts",
              "o",
              "high",
              "low",
              "c",
              "vol",
              "volCcy",
              "volCcyQuote",
              "confirm",
          ],
      )
      df = df.iloc[::-1].reset_index(drop=True)
      df["c"] = pd.to_numeric(df["c"], errors="coerce")
      df["volCcyQuote"] = pd.to_numeric(df["volCcyQuote"], errors="coerce")
      df = df.dropna(subset=["c"])
      if len(df) >= 105:
        return df
  except Exception:
    pass
  return None


def calcular_macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:
  ema_fast = close.ewm(span=fast, adjust=False).mean()
  ema_slow = close.ewm(span=slow, adjust=False).mean()
  macd_line = ema_fast - ema_slow
  signal_line = macd_line.ewm(span=signal, adjust=False).mean()
  hist_line = macd_line - signal_line
  return macd_line, signal_line, hist_line


def clasificar_mercado(inst_id: str) -> str:
  if "-SWAP" in inst_id:
    return "Futuros (SWAP)"
  if "-FUTURES" in inst_id or inst_id.count("-") >= 2:
    return "Futuros"
  return "Spot"


def evaluar_cruce_direccional(
    fast_c: float,
    slow_c: float,
    fast_p: float,
    slow_p: float,
    umbral_pct: float,
    incluir_cruce: bool,
    incluir_pre_cruce: bool,
    filtro_direccion: str,
) -> dict | None:
  """Evalúa si fast (MA 7) cruza o está por cruzar a slow (MA 25 o MA 99) hacia arriba o abajo."""
  cruzo_subir = incluir_cruce and (fast_p <= slow_p) and (fast_c > slow_c)
  cruzo_bajar = incluir_cruce and (fast_p >= slow_p) and (fast_c < slow_c)

  diff_pct = abs(fast_c - slow_c) / slow_c * 100
  diff_prev_pct = abs(fast_p - slow_p) / slow_p * 100
  convergiendo = diff_pct < diff_prev_pct

  pre_subir = (
      incluir_pre_cruce
      and not (fast_p <= slow_p and fast_c > slow_c)
      and (fast_c < slow_c)
      and convergiendo
      and (diff_pct <= umbral_pct)
  )
  pre_bajar = (
      incluir_pre_cruce
      and not (fast_p >= slow_p and fast_c < slow_c)
      and (fast_c > slow_c)
      and convergiendo
      and (diff_pct <= umbral_pct)
  )

  if filtro_direccion == "Solo Subir (Alcista)":
    if cruzo_subir:
      return {
          "sentido": "SUBIR (Alcista)",
          "estado": "🟢 Cruce al alza (Subir)",
          "gap_pct": diff_pct,
      }
    if pre_subir:
      return {
          "sentido": "SUBIR (Alcista)",
          "estado": "⏳ A punto de cruzar al alza (Subir)",
          "gap_pct": diff_pct,
      }
    return None

  if filtro_direccion == "Solo Bajar (Bajista)":
    if cruzo_bajar:
      return {
          "sentido": "BAJAR (Bajista)",
          "estado": "🔴 Cruce a la baja (Bajar)",
          "gap_pct": diff_pct,
      }
    if pre_bajar:
      return {
          "sentido": "BAJAR (Bajista)",
          "estado": "⏳ A punto de cruzar a la baja (Bajar)",
          "gap_pct": diff_pct,
      }
    return None

  # "Subir y Bajar (Ambas)"
  if cruzo_subir:
    return {
        "sentido": "SUBIR (Alcista)",
        "estado": "🟢 Cruce al alza (Subir)",
        "gap_pct": diff_pct,
    }
  if cruzo_bajar:
    return {
        "sentido": "BAJAR (Bajista)",
        "estado": "🔴 Cruce a la baja (Bajar)",
        "gap_pct": diff_pct,
    }
  if pre_subir:
    return {
        "sentido": "SUBIR (Alcista)",
        "estado": "⏳ A punto de cruzar al alza (Subir)",
        "gap_pct": diff_pct,
    }
  if pre_bajar:
    return {
        "sentido": "BAJAR (Bajista)",
        "estado": "⏳ A punto de cruzar a la baja (Bajar)",
        "gap_pct": diff_pct,
    }
  return None


def analizar_par_temporalidad(
    inst_id: str,
    tf_label: str,
    umbral_ma_pct: float,
    medias_objetivo: tuple[str, ...],
    filtro_direccion: str,
    incluir_cruce_ma: bool,
    incluir_pre_ma: bool,
    buscar_macd: bool,
    incluir_pre_macd: bool,
    umbral_macd_pct: float,
) -> list[dict]:
  bar = TIMEFRAME_MAP[tf_label]
  df = obtener_velas(inst_id, bar, limit=160)
  if df is None:
    return []

  close = df["c"]
  precio = float(close.iloc[-1])
  if precio <= 0:
    return []

  vol_24h_aprox = (
      float(df["volCcyQuote"].tail(24).sum())
      if "volCcyQuote" in df
      else 0.0
  )
  mercado = clasificar_mercado(inst_id)
  hallazgos = []

  # 1) Cruces de MA 7 contra MA 25 y/o MA 99 (para subir y/o bajar)
  if medias_objetivo and (incluir_cruce_ma or incluir_pre_ma):
    ma7 = close.rolling(window=7).mean()
    ma25 = close.rolling(window=25).mean()
    ma99 = close.rolling(window=99).mean()

    m7_c, m25_c, m99_c = (
        float(ma7.iloc[-1]),
        float(ma25.iloc[-1]),
        float(ma99.iloc[-1]),
    )
    m7_p, m25_p, m99_p = (
        float(ma7.iloc[-2]),
        float(ma25.iloc[-2]),
        float(ma99.iloc[-2]),
    )

    if not any(pd.isna(x) for x in [m7_c, m25_c, m99_c, m7_p, m25_p, m99_p]):
      checks_ma = []
      if "MA 25" in medias_objetivo:
        checks_ma.append(("MA 7 cruza MA 25", m7_c, m25_c, m7_p, m25_p))
      if "MA 99" in medias_objetivo:
        checks_ma.append(("MA 7 cruza MA 99", m7_c, m99_c, m7_p, m99_p))

      matches_por_direccion = {"SUBIR (Alcista)": [], "BAJAR (Bajista)": []}

      for etiqueta, fc, sc, fp, sp in checks_ma:
        ev = evaluar_cruce_direccional(
            fc,
            sc,
            fp,
            sp,
            umbral_pct=umbral_ma_pct,
            incluir_cruce=incluir_cruce_ma,
            incluir_pre_cruce=incluir_pre_ma,
            filtro_direccion=filtro_direccion,
        )
        if ev:
          matches_por_direccion[ev["sentido"]].append((etiqueta, ev))

      # Si MA 7 cruza tanto MA 25 como MA 99 en la misma dirección, también lo destacamos
      for sentido, lista_ev in matches_por_direccion.items():
        if not lista_ev:
          continue
        if len(lista_ev) == 2:
          nombre_ind = "MA 7 cruza MA 25 y MA 99"
          estado_txt = (
              f"{lista_ev[0][1]['estado']} + {lista_ev[1][1]['estado']}"
          )
          gap_min = min(x[1]["gap_pct"] for x in lista_ev)
        else:
          nombre_ind, ev_unico = lista_ev[0]
          estado_txt = ev_unico["estado"]
          gap_min = ev_unico["gap_pct"]

        hallazgos.append({
            "Mercado": mercado,
            "Par": inst_id,
            "TF": tf_label,
            "Indicador": nombre_ind,
            "Señal": estado_txt,
            "Sentido": sentido,
            "Distancia (%)": round(gap_min, 3),
            "Precio": precio,
            "Detalle": (
                f"MA7={m7_c:.6g} | MA25={m25_c:.6g} | MA99={m99_c:.6g}"
            ),
            "Vol. 24 velas": round(vol_24h_aprox, 0),
        })

  # 2) Cruce MACD (12, 26, 9)
  if buscar_macd:
    macd_s, sig_s, hist_s = calcular_macd(close)
    mc, mp = float(macd_s.iloc[-1]), float(macd_s.iloc[-2])
    sc_val, sp_val = float(sig_s.iloc[-1]), float(sig_s.iloc[-2])
    hc, hp = float(hist_s.iloc[-1]), float(hist_s.iloc[-2])

    if not any(pd.isna(x) for x in [mc, mp, sc_val, sp_val, hc, hp]):
      cruzo_alcista = (mp <= sp_val) and (mc > sc_val)
      cruzo_bajista = (mp >= sp_val) and (mc < sc_val)
      dist_macd_pct = abs(mc - sc_val) / precio * 100
      dist_prev_pct = abs(mp - sp_val) / precio * 100

      if cruzo_alcista and filtro_direccion != "Solo Bajar (Bajista)":
        hallazgos.append({
            "Mercado": mercado,
            "Par": inst_id,
            "TF": tf_label,
            "Indicador": "MACD (12,26,9)",
            "Señal": "⚡ Cruce MACD Alcista (Subir)",
            "Sentido": "SUBIR (Alcista)",
            "Distancia (%)": round(dist_macd_pct, 4),
            "Precio": precio,
            "Detalle": f"MACD={mc:.6g} | Signal={sc_val:.6g} | Hist={hc:+.6g}",
            "Vol. 24 velas": round(vol_24h_aprox, 0),
        })
      elif cruzo_bajista and filtro_direccion != "Solo Subir (Alcista)":
        hallazgos.append({
            "Mercado": mercado,
            "Par": inst_id,
            "TF": tf_label,
            "Indicador": "MACD (12,26,9)",
            "Señal": "🔻 Cruce MACD Bajista (Bajar)",
            "Sentido": "BAJAR (Bajista)",
            "Distancia (%)": round(dist_macd_pct, 4),
            "Precio": precio,
            "Detalle": f"MACD={mc:.6g} | Signal={sc_val:.6g} | Hist={hc:+.6g}",
            "Vol. 24 velas": round(vol_24h_aprox, 0),
        })
      elif incluir_pre_macd and dist_macd_pct <= umbral_macd_pct and dist_macd_pct < dist_prev_pct:
        if mc < sc_val and filtro_direccion != "Solo Bajar (Bajista)":
          hallazgos.append({
              "Mercado": mercado,
              "Par": inst_id,
              "TF": tf_label,
              "Indicador": "MACD (12,26,9)",
              "Señal": "⏳ A punto de cruzar MACD (Subir)",
              "Sentido": "SUBIR (Alcista)",
              "Distancia (%)": round(dist_macd_pct, 4),
              "Precio": precio,
              "Detalle": f"MACD={mc:.6g} | Signal={sc_val:.6g} | Hist={hc:+.6g}",
              "Vol. 24 velas": round(vol_24h_aprox, 0),
          })
        elif mc > sc_val and filtro_direccion != "Solo Subir (Alcista)":
          hallazgos.append({
              "Mercado": mercado,
              "Par": inst_id,
              "TF": tf_label,
              "Indicador": "MACD (12,26,9)",
              "Señal": "⏳ A punto de cruzar MACD (Bajar)",
              "Sentido": "BAJAR (Bajista)",
              "Distancia (%)": round(dist_macd_pct, 4),
              "Precio": precio,
              "Detalle": f"MACD={mc:.6g} | Signal={sc_val:.6g} | Hist={hc:+.6g}",
              "Vol. 24 velas": round(vol_24h_aprox, 0),
          })

  return hallazgos


# --- Barra lateral ---
st.sidebar.header("Configuración del Bot")

modo_mercado = st.sidebar.selectbox(
    "Mercado OKX",
    [
        "Futuros (SWAP)",
        "Futuros (SWAP + FUTURES)",
        "Spot",
        "Ambos (Futuros + Spot)",
    ],
    index=0,
)
quote_ccy = st.sidebar.selectbox("Moneda cotizada", ["USDT", "USDC"], index=0)

if modo_mercado == "Futuros (SWAP)":
  mercados_api = ("SWAP",)
elif modo_mercado == "Futuros (SWAP + FUTURES)":
  mercados_api = ("SWAP", "FUTURES")
elif modo_mercado == "Spot":
  mercados_api = ("SPOT",)
else:
  mercados_api = ("SWAP", "FUTURES", "SPOT")

timeframes_sel = st.sidebar.multiselect(
    "Temporalidades",
    ["15m", "1h", "4h", "1D"],
    default=["15m", "1h", "4h", "1D"],
)

filtro_direccion = st.sidebar.radio(
    "Dirección del cruce",
    ["Subir y Bajar (Ambas)", "Solo Subir (Alcista)", "Solo Bajar (Bajista)"],
    index=0,
)

st.sidebar.subheader("Filtro MA 7 vs MA 25 / MA 99")
medias_objetivo = st.sidebar.multiselect(
    "¿A qué media(s) cruza MA 7?",
    ["MA 25", "MA 99"],
    default=["MA 25", "MA 99"],
)
incluir_cruce_ma = st.sidebar.checkbox("Incluir cruce MA 7 ya ocurrido", value=True)
incluir_pre_ma = st.sidebar.checkbox("Incluir MA 7 a punto de cruzar", value=True)
umbral_ma_pct = st.sidebar.slider(
    "Umbral cercanía MA 7 (%)",
    min_value=0.05,
    max_value=3.00,
    value=0.60,
    step=0.05,
    disabled=not incluir_pre_ma,
)

st.sidebar.subheader("Filtro MACD (12, 26, 9)")
buscar_macd = st.sidebar.checkbox("Buscar cruce MACD", value=True)
incluir_pre_macd = st.sidebar.checkbox(
    "Incluir MACD a punto de cruzar",
    value=True,
    disabled=not buscar_macd,
)
umbral_macd_pct = st.sidebar.slider(
    "Umbral cercanía MACD (% del precio)",
    min_value=0.01,
    max_value=0.50,
    value=0.08,
    step=0.01,
    disabled=not (buscar_macd and incluir_pre_macd),
)

st.sidebar.subheader("Rendimiento")
max_pares = st.sidebar.slider(
    "Máx. pares a escanear (0 = todos)",
    min_value=0,
    max_value=500,
    value=150,
    step=25,
)
hilos = st.sidebar.slider(
    "Hilos paralelos", min_value=4, max_value=20, value=10, step=2
)

todos_pares = obtener_pares_okx(mercados_api, quote_ccy)
pares_objetivo = todos_pares if max_pares == 0 else todos_pares[:max_pares]

st.sidebar.caption(
    f"Disponibles en OKX: `{len(todos_pares)}` | A escanear: `{len(pares_objetivo)}`"
)

# --- Ejecución ---
if st.button("🚀 Ejecutar Bot de Cruces (MA 7 + MACD)"):
  ma_activa = bool(medias_objetivo) and (incluir_cruce_ma or incluir_pre_ma)
  if not timeframes_sel:
    st.warning("Selecciona al menos una temporalidad.")
  elif not ma_activa and not buscar_macd:
    st.warning("Activa al menos el filtro de MA 7 o el de MACD.")
  elif not pares_objetivo:
    st.error("No se pudieron obtener pares desde OKX.")
  else:
    tareas = [(par, tf) for par in pares_objetivo for tf in timeframes_sel]
    total_tareas = len(tareas)
    resultados = []

    barra = st.progress(0)
    estado = st.empty()
    hechas = 0

    with ThreadPoolExecutor(max_workers=hilos) as pool:
      futuros = {
          pool.submit(
              analizar_par_temporalidad,
              par,
              tf,
              umbral_ma_pct,
              tuple(medias_objetivo),
              filtro_direccion,
              incluir_cruce_ma,
              incluir_pre_ma,
              buscar_macd,
              incluir_pre_macd,
              umbral_macd_pct,
          ): (par, tf)
          for par, tf in tareas
      }
      for fut in as_completed(futuros):
        hechas += 1
        par, tf = futuros[fut]
        try:
          res_lista = fut.result()
          if res_lista:
            resultados.extend(res_lista)
        except Exception:
          pass

        if hechas % 10 == 0 or hechas == total_tareas:
          barra.progress(hechas / total_tareas)
          estado.caption(
              f"Escaneando {hechas}/{total_tareas} ({par} · {tf})..."
          )

    estado.empty()
    barra.empty()

    if not resultados:
      st.info(
          "No se encontraron señales que cumplan el filtro de cruce/dirección "
          "y umbrales actuales. Prueba ampliar los umbrales (%) o cambiar a "
          "'Subir y Bajar (Ambas)'."
      )
    else:
      df_res = pd.DataFrame(resultados).sort_values(
          by=["Distancia (%)", "TF"], ascending=[True, True]
      )
      st.success(f"Señales detectadas: **{len(df_res)}**")

      col_f1, col_f2, col_f3 = st.columns(3)
      with col_f1:
        mercados_disp = sorted(df_res["Mercado"].unique().tolist())
        merc_filtro = st.multiselect(
            "Filtrar por mercado",
            options=mercados_disp,
            default=mercados_disp,
        )
      with col_f2:
        tf_filtro = st.multiselect(
            "Filtrar por temporalidad",
            options=timeframes_sel,
            default=timeframes_sel,
        )
      with col_f3:
        sentidos_disp = sorted(df_res["Sentido"].unique().tolist())
        sent_filtro = st.multiselect(
            "Filtrar por sentido (Subir / Bajar)",
            options=sentidos_disp,
            default=sentidos_disp,
        )

      df_filtrado = df_res[
          df_res["Mercado"].isin(merc_filtro)
          & df_res["TF"].isin(tf_filtro)
          & df_res["Sentido"].isin(sent_filtro)
      ]
      st.dataframe(df_filtrado, use_container_width=True, hide_index=True)
