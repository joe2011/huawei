from datetime import datetime
import json
import os
import socket
import statistics
import subprocess
import sys
import threading
import time
from huawei_lte_api.Client import Client
from huawei_lte_api.Connection import Connection
from huawei_lte_api.enums.net import NetworkModeEnum

# Configurazione del router
ROUTER_IP = "192.168.8.1"
USERNAME = "admin"
PASSWORD = "mia password"  # Inserisci la tua password

# ==============================================================================
# GESTIONE PERCORSI SU ANDROID (PYDROID3) E PC
# ==============================================================================
if os.path.exists("/storage/emulated/0") and "cache" in os.path.abspath(__file__):
    DATA_DIR = "/storage/emulated/0/Huawei_B535_Manager"
else:
    DATA_DIR = os.path.dirname(os.path.abspath(__file__))

os.makedirs(DATA_DIR, exist_ok=True)
PROFILES_FILE = os.path.join(DATA_DIR, "profili_bts.json")
TESTS_DB_FILE = os.path.join(DATA_DIR, "database_test_bts.json")

# Bande LTE supportate dal B535-232
LTE_BANDS = {
    1: "B1 (2100 MHz)",
    3: "B3 (1800 MHz)",
    7: "B7 (2600 MHz)",
    8: "B8 (900 MHz)",
    20: "B20 (800 MHz)",
    28: "B28 (700 MHz)",
    38: "B38 (2600 MHz TDD)",
    40: "B40 (2300 MHz TDD)",
}

# Memorizza l'ultima combo desiderata nella sessione per il check manuale
TARGET_COMBO = {"primary": None, "secondary": []}


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def load_json_list(filepath):
    """Carica una lista JSON da file (profili o database test)."""
    if not os.path.exists(filepath):
        return []
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def save_json_list(filepath, data_list):
    """Salva una lista JSON su file."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data_list, f, indent=4, ensure_ascii=False)


def append_test_record(test_type, summary, details):
    """Aggiunge un record cronologico al database JSON dei test."""
    db = load_json_list(TESTS_DB_FILE)
    record = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tipo_test": test_type,
        "riepilogo": summary,
        "dati": details,
    }
    db.append(record)
    save_json_list(TESTS_DB_FILE, db)
    print(f"💾 Risultato salvato nel database test ({os.path.basename(TESTS_DB_FILE)})!")


def load_profiles():
    return load_json_list(PROFILES_FILE)


def save_profiles(profiles):
    save_json_list(PROFILES_FILE, profiles)


def parse_metric(val_str):
    """Estrae il valore numerico da stringhe come '-85dBm' o '12dB'."""
    if not val_str:
        return -999.0
    cleaned = "".join(c for c in str(val_str) if c.isdigit() or c in ".-")
    try:
        return float(cleaned)
    except ValueError:
        return -999.0


def make_bar(val, min_val, max_val, length=15):
    """Crea una barra visiva per facilitare il puntamento dell'antenna."""
    if val <= -999:
        return "[N/D]"
    ratio = max(0.0, min(1.0, (val - min_val) / (max_val - min_val)))
    filled = int(round(length * ratio))
    return "[" + "█" * filled + "░" * (length - filled) + "]"


def bands_to_hex(band_list):
    """Converte una lista di bande (es. [1, 3, 20]) nella bitmask esadecimale richiesta da Huawei."""
    mask = 0
    for b in band_list:
        mask |= 1 << (b - 1)
    return hex(mask)[2:].upper()


def get_unlocked_bands_list(hex_str):
    """Restituisce la lista numerica delle bande sbloccate dalla bitmask."""
    if not hex_str or hex_str.upper() in ["7FFFFFFFFFFFFFFF", "20800800C5"]:
        return []
    mask = int(hex_str, 16)
    return [b for b in sorted(LTE_BANDS.keys()) if mask & (1 << (b - 1))]


def hex_to_bands(hex_str):
    """Decodifica la bitmask esadecimale del router nelle bande attualmente sbloccate."""
    unlocked = get_unlocked_bands_list(hex_str)
    if not unlocked:
        if not hex_str or hex_str.upper() in ["7FFFFFFFFFFFFFFF", "20800800C5"]:
            return "AUTO (Tutte)"
        return f"Custom ({hex_str})"
    return " + ".join([f"B{b}" for b in unlocked])


def get_enbid_and_sector(cell_id):
    """Calcola l'eNB ID e il settore dal Cell ID (logica Miononno)."""
    try:
        hex_id = hex(int(cell_id))[2:].zfill(7)
        enbid = int(hex_id[:-2], 16)
        sector = int(hex_id[-2:], 16)
        return enbid, sector
    except Exception:
        return None, None


def get_operator_info(client):
    """Recupera il nome dell'operatore e il codice PLMN (MCC+MNC) dalla SIM."""
    try:
        plmn_info = client.net.current_plmn()
        name = plmn_info.get("FullName") or plmn_info.get("ShortName") or "N/D"
        numeric = plmn_info.get("Numeric", "")
        return name, numeric
    except Exception:
        return "N/D", ""


def get_current_radio_snapshot(client):
    """Cattura uno snapshot sintetico dei parametri radio correnti."""
    try:
        signal = client.device.signal()
        status = client.monitoring.status()
        net_mode = client.net.net_mode()
        enbid, sector = get_enbid_and_sector(signal.get("cell_id", ""))
        return {
            "banda_primaria": f"B{signal.get('band', 'N/D')}",
            "aggregazione_4g_plus": status.get("CurrentNetworkTypeEx", "") == "1011",
            "bande_abilitate": hex_to_bands(net_mode.get("LTEBand", "")),
            "enbid": enbid,
            "settore": sector,
            "pci": signal.get("pci", "N/D"),
            "rsrp": signal.get("rsrp", "N/D"),
            "rsrq": signal.get("rsrq", "N/D"),
            "sinr": signal.get("sinr", "N/D"),
            "rssi": signal.get("rssi", "N/D"),
        }
    except Exception:
        return {}


def show_status(client, show_bars=False):
    """Visualizza tutti i parametri radio, l'eNB ID, le bande impostate e le celle vicine."""
    signal = client.device.signal()
    status = client.monitoring.status()
    net_mode = client.net.net_mode()
    op_name, plmn = get_operator_info(client)

    band_id = signal.get("band", "N/D")
    try:
        band_name = LTE_BANDS.get(int(band_id), f"Banda {band_id}")
    except ValueError:
        band_name = str(band_id)

    network_type = status.get("CurrentNetworkTypeEx", "")
    is_4g_plus = "Sì (4G+ / CA attiva)" if network_type == "1011" else "No (Solo 4G)"
    allowed_bands = hex_to_bands(net_mode.get("LTEBand", ""))
    enbid, sector = get_enbid_and_sector(signal.get("cell_id", ""))
    enbid_str = f"{enbid} (Settore {sector})" if enbid is not None else "N/D"
    nei_cells = signal.get("nei_cellid", "")

    rsrp_val = parse_metric(signal.get("rsrp"))
    sinr_val = parse_metric(signal.get("sinr"))

    rsrp_bar = f" {make_bar(rsrp_val, -115, -75)}" if show_bars else ""
    sinr_bar = f" {make_bar(sinr_val, 0, 25)}" if show_bars else ""

    print("\n" + "=" * 56)
    print("📡 STATO SEGNALE & CELLE HUAWEI B535-232")
    print("=" * 56)
    print(f"• Operatore        : {op_name} ({plmn})" if plmn else f"• Operatore        : {op_name}")
    print(f"• Banda Primaria   : {band_name}")
    print(f"• Aggregazione     : {is_4g_plus}")
    print(f"• Bande Abilitate  : {allowed_bands}")
    print(f"• eNB ID (BTS)     : {enbid_str}")
    print(f"• Cell ID / PCI    : {signal.get('cell_id', 'N/D')} / {signal.get('pci', 'N/D')}")
    if nei_cells:
        print(f"• Celle Adiacenti  : {nei_cells}")
    print(f"• Larghezza Banda  : DL {signal.get('dlbandwidth', 'N/D')} / UL {signal.get('ulbandwidth', 'N/D')}")
    print("-" * 56)
    print(f"• RSRP (Potenza)   : {signal.get('rsrp', 'N/D'):<8}{rsrp_bar} (Ottimo: > -80 dBm)")
    print(f"• RSRQ (Qualità)   : {signal.get('rsrq', 'N/D'):<8} (Ottimo: > -10 dB)")
    print(f"• SINR (Rumore)    : {signal.get('sinr', 'N/D'):<8}{sinr_bar} (Ottimo: > 20 dB)")
    print(f"• RSSI             : {signal.get('rssi', 'N/D')}")
    print(f"• Frequenze DL/UL  : {signal.get('dlfrequency', 'N/D')} / {signal.get('ulfrequency', 'N/D')}")
    print("=" * 56)


# ==============================================================================
# MOTORE SPEEDTEST OOKLA CON FORZATURA COORDINATE CAMPANIA/ITALIA + BUFFERBLOAT
# ==============================================================================
# Perché nella v13 si collegava ancora a un server in Serbia:
# L'endpoint legacy di `speedtest-cli` (`speedtest-servers-static.php`) restituisce
# SOLO i 10 server più vicini alle coordinate GeoIP del tuo IP pubblico! Se il tuo
# operatore mobile (es. WindTre / Very / CoopVoce / MVNO) ha un blocco IP visto
# nei Balcani/Serbia, `get_servers()` scarica SOLO 10 server serbi e ignora la
# lista `servers=[...]` se non sono tra quei 10!
# Soluzione nella v14:
# 1) Sovrascriviamo `st.lat` e `st.lon` con le coordinate geografiche della
#    Campania (41.13° N, 14.48° E - area Benevento/Caserta) prima di chiamare
#    `get_servers()`, oppure interroghiamo l'API JSON moderna di Ookla
#    (`https://www.speedtest.net/api/js/servers?engine=js&search=Napoli` / `Roma` /
#    `Milano`) che restituisce i veri server italiani attivi con i loro URL
#    `upload.php`, inserendoli direttamente in `st.servers`!

def _ensure_speedtest_lib():
    """Importa speedtest-cli, installandolo automaticamente via pip se mancante."""
    try:
        import speedtest
        return speedtest
    except ImportError:
        print("⏳ Prima esecuzione: installazione libreria ufficiale 'speedtest-cli'...")
        try:
            subprocess.check_call(
                [sys.executable, "-m", "pip", "install", "-q", "speedtest-cli"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            import speedtest
            print("✅ Libreria 'speedtest-cli' installata con successo!")
            return speedtest
        except Exception as e:
            print(f"❌ Impossibile installare speedtest-cli ({e}).")
            return None


def _fetch_italian_servers_from_ookla_api():
    """Interroga l'API di ricerca Ookla per ottenere veri server attivi a Napoli, Roma e Milano."""
    import urllib.request
    found = []
    seen_ids = set()
    for city in ["Napoli", "Roma", "Milano"]:
        url = f"https://www.speedtest.net/api/js/servers?engine=js&search={city}&limit=10"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                items = json.loads(resp.read().decode("utf-8"))
                for item in items:
                    cc = str(item.get("cc", "")).upper()
                    country = str(item.get("country", "")).lower()
                    sid = str(item.get("id", ""))
                    if (cc == "IT" or country in ["italy", "italia"]) and sid and sid not in seen_ids:
                        seen_ids.add(sid)
                        found.append(item)
        except Exception:
            continue
    return found


def _select_italian_ookla_server(st):
    """Forza la selezione di un server Ookla italiano (Napoli / Roma / Milano) ignorando il GeoIP."""
    # Imposta le coordinate reali (area Benevento/Campania) così Ookla non usa il GeoIP estero
    st.lat = 41.13
    st.lon = 14.48

    # Metodo 1: Scarica i veri server italiani aggiornati dall'API di ricerca Ookla
    it_items = _fetch_italian_servers_from_ookla_api()
    if it_items:
        st.servers.clear()
        for item in it_items:
            try:
                s_lat = float(item.get("lat", 41.9))
                s_lon = float(item.get("lon", 12.5))
                dist = st.distance((st.lat, st.lon), (s_lat, s_lon))
                srv_obj = {
                    "id": str(item["id"]),
                    "url": item["url"],
                    "lat": str(s_lat),
                    "lon": str(s_lon),
                    "name": item.get("name", "Italia"),
                    "country": item.get("country", "Italy"),
                    "cc": item.get("cc", "IT"),
                    "sponsor": item.get("sponsor", "Ookla IT"),
                    "host": item.get("host", ""),
                    "d": dist,
                }
                st.servers.setdefault(dist, []).append(srv_obj)
            except Exception:
                continue
        if st.servers:
            return st.get_best_server()

    # Metodo 2: Ricarica l'elenco server con le coordinate italiane forzate e filtra IT
    st.servers.clear()
    all_servers = st.get_servers()
    italian_dict = {}
    for dist, srv_list in all_servers.items():
        it_srvs = [
            s for s in srv_list
            if str(s.get("country", "")).lower() in ["italy", "italia"]
            or str(s.get("cc", "")).upper() == "IT"
        ]
        if it_srvs:
            italian_dict[dist] = it_srvs

    if italian_dict:
        st.servers = italian_dict
        return st.get_best_server()

    # Metodo 3: Fallback estremo
    st.get_servers()
    return st.get_best_server()


def _single_ping(timeout=2.0):
    """Misura il vero RTT TCP verso 1.1.1.1:443 in millisecondi."""
    t0 = time.perf_counter()
    with socket.create_connection(("1.1.1.1", 443), timeout=timeout):
        return (time.perf_counter() - t0) * 1000.0


def _ping_worker(stop_event, samples_list):
    """Thread parallelo che campiona il ping sotto carico durante Download o Upload."""
    while not stop_event.is_set():
        try:
            ms = _single_ping(timeout=1.5)
            samples_list.append(ms)
        except Exception:
            pass
        stop_event.wait(0.20)


def _evaluate_bufferbloat(idle_ms, dl_ms, ul_ms):
    """Calcola il voto Bufferbloat (A+ -> F) in base all'aumento di latenza sotto carico."""
    if idle_ms <= 0:
        return "N/D", 0.0
    deltas = []
    if dl_ms > 0:
        deltas.append(max(0.0, dl_ms - idle_ms))
    if ul_ms > 0:
        deltas.append(max(0.0, ul_ms - idle_ms))
    if not deltas:
        return "N/D", 0.0

    worst_delta = max(deltas)
    if worst_delta < 15:
        grade = "A+ (Eccellente - zero lag sotto carico)"
    elif worst_delta < 35:
        grade = "A  (Ottimo - gaming/call fluidi)"
    elif worst_delta < 70:
        grade = "B  (Buono - lieve aumento sotto saturazione)"
    elif worst_delta < 140:
        grade = "C  (Discreto - bufferbloat moderato)"
    elif worst_delta < 250:
        grade = "D  (Alto - latenza elevata sotto carico)"
    else:
        grade = "F  (Severo - forte saturazione coda modem)"
    return grade, worst_delta


def run_speedtest(client=None, label=None, save_to_db=True):
    """Esegue uno speedtest su server Ookla italiani con Ping Idle, Ping DL, Ping UL e Bufferbloat."""
    print("\n" + "=" * 64)
    title = f"🚀 SPEEDTEST OOKLA ITALIA & BUFFERBLOAT ({label})" if label else "🚀 SPEEDTEST OOKLA ITALIA & BUFFERBLOAT"
    print(title)
    print("=" * 64)

    radio_snap = get_current_radio_snapshot(client) if client else {}
    if radio_snap:
        ca_str = "4G+" if radio_snap.get("aggregazione_4g_plus") else "4G"
        print(
            f"• Rete attiva      : {radio_snap.get('banda_primaria')} ({ca_str}) "
            f"| eNB {radio_snap.get('enbid')} | SINR {radio_snap.get('sinr')}"
        )

    # 1. Misura Latenza a riposo (Idle Ping + Jitter)
    idle_pings = []
    print("• Ping a riposo    : ", end="", flush=True)
    for _ in range(10):
        try:
            ms = _single_ping(timeout=2.0)
            idle_pings.append(ms)
            print(".", end="", flush=True)
        except Exception:
            print("x", end="", flush=True)
        time.sleep(0.08)

    if idle_pings:
        idle_med = statistics.median(idle_pings)
        jitter_ms = statistics.stdev(idle_pings) if len(idle_pings) > 1 else 0.0
        print(f" {idle_med:.1f} ms  (Jitter: {jitter_ms:.1f} ms)")
    else:
        idle_med = -1.0
        jitter_ms = -1.0
        print(" N/D")

    st_lib = _ensure_speedtest_lib()
    if st_lib is None:
        return {
            "ping_idle": idle_med,
            "ping_dl": -1.0,
            "ping_ul": -1.0,
            "jitter": jitter_ms,
            "download": 0.0,
            "upload": 0.0,
            "grade": "N/D",
            "raw": {},
        }

    print("• Ricerca server   : selezione miglior server Ookla in Italia...", end="", flush=True)
    try:
        st = st_lib.Speedtest(secure=True)
        best_srv = _select_italian_ookla_server(st)
        srv_name = f"{best_srv.get('sponsor', 'Ookla')} - {best_srv.get('name', '')} ({best_srv.get('country', 'IT')})"
        print(f"\r• Server Ookla     : {srv_name}                         ")
    except Exception as e:
        print(f"\r• Server Ookla     : Errore selezione server ({e})")
        return {
            "ping_idle": idle_med,
            "ping_dl": -1.0,
            "ping_ul": -1.0,
            "jitter": jitter_ms,
            "download": 0.0,
            "upload": 0.0,
            "grade": "N/D",
            "raw": {},
        }

    # 2. Download Ookla + Ping sotto carico Download
    dl_mbps = 0.0
    dl_pings = []
    stop_dl = threading.Event()
    t_dl_ping = threading.Thread(target=_ping_worker, args=(stop_dl, dl_pings), daemon=True)

    print("• Test Download    : in corso su server italiano + ping carico...", end="", flush=True)
    t_dl_ping.start()
    try:
        dl_bps = st.download()
        dl_mbps = dl_bps / 1_000_000.0
    except Exception as e:
        print(f"\r• Download         : Errore ({e})                                ")
    finally:
        stop_dl.set()
        t_dl_ping.join(timeout=1.5)

    dl_ping_med = statistics.median(dl_pings) if dl_pings else -1.0
    if dl_ping_med > 0 and idle_med > 0:
        dl_delta = dl_ping_med - idle_med
        sign = "+" if dl_delta >= 0 else ""
        dl_ping_str = f"{dl_ping_med:.1f} ms ({sign}{dl_delta:.1f} ms)"
    elif dl_ping_med > 0:
        dl_ping_str = f"{dl_ping_med:.1f} ms"
    else:
        dl_ping_str = "N/D"
    print(f"\r• Download         : {dl_mbps:>7.2f} Mbps  |  Ping DL: {dl_ping_str}          ")

    # 3. Upload Ookla + Ping sotto carico Upload
    ul_mbps = 0.0
    ul_pings = []
    stop_ul = threading.Event()
    t_ul_ping = threading.Thread(target=_ping_worker, args=(stop_ul, ul_pings), daemon=True)

    print("• Test Upload      : in corso su server italiano + ping carico...", end="", flush=True)
    t_ul_ping.start()
    try:
        ul_bps = st.upload(pre_allocate=False)
        ul_mbps = ul_bps / 1_000_000.0
    except Exception as e:
        print(f"\r• Upload           : Errore ({e})                                ")
    finally:
        stop_ul.set()
        t_ul_ping.join(timeout=1.5)

    ul_ping_med = statistics.median(ul_pings) if ul_pings else -1.0
    if ul_ping_med > 0 and idle_med > 0:
        ul_delta = ul_ping_med - idle_med
        sign = "+" if ul_delta >= 0 else ""
        ul_ping_str = f"{ul_ping_med:.1f} ms ({sign}{ul_delta:.1f} ms)"
    elif ul_ping_med > 0:
        ul_ping_str = f"{ul_ping_med:.1f} ms"
    else:
        ul_ping_str = "N/D"
    print(f"\r• Upload           : {ul_mbps:>7.2f} Mbps  |  Ping UL: {ul_ping_str}          ")

    grade, _ = _evaluate_bufferbloat(idle_med, dl_ping_med, ul_ping_med)
    short_grade = grade.split(" ")[0]
    print("-" * 64)
    print(f"• Bufferbloat      : {grade}")
    print("=" * 64)

    result_data = {
        "etichetta": label or "Test Manuale",
        "server_ookla": srv_name,
        "download_mbps": round(dl_mbps, 2),
        "upload_mbps": round(ul_mbps, 2),
        "ping_idle_ms": round(idle_med, 1) if idle_med > 0 else None,
        "ping_dl_ms": round(dl_ping_med, 1) if dl_ping_med > 0 else None,
        "ping_ul_ms": round(ul_ping_med, 1) if ul_ping_med > 0 else None,
        "jitter_ms": round(jitter_ms, 1) if jitter_ms >= 0 else None,
        "bufferbloat_voto": short_grade,
        "rete": radio_snap,
    }

    if save_to_db:
        summary = (
            f"DL {dl_mbps:.1f} Mbps | UL {ul_mbps:.1f} Mbps | "
            f"Ping {idle_med:.0f}ms (DL {dl_ping_med:.0f}ms / UL {ul_ping_med:.0f}ms) | Bloat {short_grade}"
        )
        append_test_record("Speedtest & Bufferbloat", summary, result_data)

    return {
        "ping_idle": idle_med,
        "ping_dl": dl_ping_med,
        "ping_ul": ul_ping_med,
        "jitter": jitter_ms,
        "download": dl_mbps,
        "upload": ul_mbps,
        "grade": short_grade,
        "raw": result_data,
    }


def set_bands_miononno(client, primary_band, secondary_bands=None, silent=False, update_target=True):
    """Replica la logica Miononno: forza prima la banda primaria, poi aggiunge le secondarie."""
    if secondary_bands is None:
        secondary_bands = []

    if update_target:
        TARGET_COMBO["primary"] = primary_band
        TARGET_COMBO["secondary"] = secondary_bands

    if not silent:
        print(f"\n⏳ [1/2] Forzatura Banda Primaria B{primary_band}...")
    primary_hex = bands_to_hex([primary_band])
    client.net.set_net_mode(
        lteband=primary_hex,
        networkband="3FFFFFFF",
        networkmode=NetworkModeEnum.MODE_4G_ONLY,
    )
    time.sleep(4)

    all_bands = sorted(list(set([primary_band] + secondary_bands)))
    if len(all_bands) > 1:
        if not silent:
            sec_str = "+".join([f"B{b}" for b in secondary_bands])
            print(f"⏳ [2/2] Sblocco bande secondarie ({sec_str}) per 4G+...")
        all_hex = bands_to_hex(all_bands)
        client.net.set_net_mode(
            lteband=all_hex,
            networkband="3FFFFFFF",
            networkmode=NetworkModeEnum.MODE_4G_ONLY,
        )
        time.sleep(4)

    if not silent:
        print("✅ Operazione completata!")
        show_status(client)


def set_auto_bands(client, silent=False):
    """Ripristina la selezione automatica delle bande."""
    TARGET_COMBO["primary"] = None
    TARGET_COMBO["secondary"] = []
    if not silent:
        print("\n⏳ Ripristino modalità AUTO (tutte le bande)...")
    client.net.set_net_mode(
        lteband="7FFFFFFFFFFFFFFF",
        networkband="3FFFFFFF",
        networkmode=NetworkModeEnum.MODE_AUTO,
    )
    time.sleep(3)
    if not silent:
        print("✅ Modalità AUTO ripristinata!")
        show_status(client)


def restore_previous_state(client, prev_lteband, prev_netmode):
    """Ripristina esattamente la maschera bande e modalità rete presenti prima di un test/radar."""
    print("\n⏳ Ripristino configurazione precedente...")
    client.net.set_net_mode(
        lteband=prev_lteband,
        networkband="3FFFFFFF",
        networkmode=prev_netmode,
    )
    time.sleep(3)
    print("✅ Configurazione precedente ripristinata!")
    show_status(client)


def manage_quick_profiles(client):
    """Menu di gestione dei profili rapidi salvati in profili_bts.json."""
    while True:
        profiles = load_profiles()
        print("\n" + "=" * 62)
        print("⚡ PROFILI RAPIDI BTS")
        print(f"   Cartella file: {DATA_DIR}")
        print("=" * 62)

        if profiles:
            for idx, p in enumerate(profiles, 1):
                secs = p.get("secondary", [])
                combo_str = f"B{p['primary']}" + (f"+{'+'.join([f'B{s}' for s in secs])}" if secs else "")
                bts_note = f" | eNB {p['enbid']}" if p.get("enbid") else ""
                speed_note = f" | {p['last_dl']:.1f} Mbps (Bloat {p.get('last_grade', '-')})" if p.get("last_dl") else ""
                print(f"{idx}. {p['name']}  -->  [{combo_str}{bts_note}{speed_note}]")
        else:
            print("   (Nessun profilo salvato al momento)")

        print("-" * 62)
        print("A. Salva configurazione ATTUALE come nuovo profilo")
        if profiles:
            print("S. Confronta tutti i profili salvati con Speedtest & Bufferbloat")
            print("E. Elimina un profilo salvato")
        print("0. Torna al menu principale")

        scelta = input("\nScegli il numero del profilo da applicare oppure [A/S/E/0]: ").strip().lower()

        if scelta == "0":
            break
        elif scelta == "a":
            signal = client.device.signal()
            net_mode = client.net.net_mode()
            unlocked = get_unlocked_bands_list(net_mode.get("LTEBand", ""))
            enbid, _ = get_enbid_and_sector(signal.get("cell_id", ""))

            try:
                curr_prim = int(signal.get("band"))
            except (TypeError, ValueError):
                curr_prim = TARGET_COMBO["primary"]

            if curr_prim is None:
                print("❌ Impossibile rilevare la banda primaria attuale.")
                continue

            if TARGET_COMBO["primary"] == curr_prim and TARGET_COMBO["secondary"]:
                curr_secs = TARGET_COMBO["secondary"]
            else:
                curr_secs = [b for b in unlocked if b != curr_prim]

            combo_preview = f"B{curr_prim}" + (f"+{'+'.join([f'B{s}' for s in curr_secs])}" if curr_secs else "")
            print(f"\nConfigurazione rilevata: {combo_preview} (BTS eNB ID: {enbid if enbid else 'N/D'})")
            nome = input("Dai un nome a questo profilo (es. BTS Casa Giorno): ").strip()
            if not nome:
                print("❌ Nome non valido, salvataggio annullato.")
                continue

            do_speed = input("Vuoi eseguire anche uno Speedtest/Bufferbloat da salvare nel profilo? [s/n]: ").strip().lower()
            last_dl = None
            last_grade = None
            if do_speed == "s":
                res = run_speedtest(client, label=nome, save_to_db=True)
                last_dl = res["download"]
                last_grade = res["grade"]

            profiles.append({
                "name": nome,
                "primary": curr_prim,
                "secondary": curr_secs,
                "enbid": enbid,
                "last_dl": last_dl,
                "last_grade": last_grade,
            })
            save_profiles(profiles)
            print(f"✅ Profilo '{nome}' salvato in:\n   {PROFILES_FILE}")

        elif scelta == "s" and profiles:
            print("\n🏁 Avvio confronto Speedtest & Bufferbloat su tutti i profili salvati...")
            benchmark = []
            db_details = []
            for p in profiles:
                print(f"\n⏳ Attivazione profilo '{p['name']}'...")
                set_bands_miononno(client, p["primary"], p.get("secondary", []), silent=True, update_target=False)
                time.sleep(2)
                res = run_speedtest(client, label=p["name"], save_to_db=False)
                p["last_dl"] = res["download"]
                p["last_grade"] = res["grade"]
                benchmark.append((p, res))
                db_details.append({"profilo": p["name"], **res["raw"]})

            save_profiles(profiles)
            benchmark.sort(key=lambda x: x[1]["download"], reverse=True)

            best_prof, best_res = benchmark[0]
            append_test_record(
                "Confronto Profili BTS",
                f"Migliore: {best_prof['name']} ({best_res['download']:.1f} Mbps, Bloat {best_res['grade']})",
                db_details,
            )

            print("\n" + "=" * 82)
            print("🏆 CLASSIFICA PROFILI (VELOCITÀ & BUFFERBLOAT)")
            print("=" * 82)
            print(f"{'Pos':<4} {'Profilo':<20} {'Download':<12} {'Upload':<11} {'Idle':<8} {'Ping DL':<9} {'Ping UL':<9} {'Bloat'}")
            print("-" * 82)
            for i, (prof, r) in enumerate(benchmark, 1):
                p_idle = f"{r['ping_idle']:.0f}ms" if r["ping_idle"] > 0 else "N/D"
                p_dl = f"{r['ping_dl']:.0f}ms" if r["ping_dl"] > 0 else "N/D"
                p_ul = f"{r['ping_ul']:.0f}ms" if r["ping_ul"] > 0 else "N/D"
                print(f"{i:<4} {prof['name']:<20} {r['download']:>6.1f} Mbps  {r['upload']:>5.1f} Mbps  {p_idle:<8} {p_dl:<9} {p_ul:<9} {r['grade']}")
            print("=" * 82)

            app = input(f"\nVuoi lasciare attivo il profilo più veloce ({best_prof['name']})? [s/n]: ").strip().lower()
            if app == "s":
                set_bands_miononno(client, best_prof["primary"], best_prof.get("secondary", []), silent=False, update_target=True)

        elif scelta == "e" and profiles:
            try:
                del_idx = int(input("Inserisci il numero del profilo da eliminare: ").strip()) - 1
                if 0 <= del_idx < len(profiles):
                    removed = profiles.pop(del_idx)
                    save_profiles(profiles)
                    print(f"🗑️ Profilo '{removed['name']}' eliminato.")
                else:
                    print("❌ Numero non valido.")
            except ValueError:
                print("❌ Inserisci un numero valido.")

        elif scelta.isdigit():
            idx = int(scelta) - 1
            if 0 <= idx < len(profiles):
                prof = profiles[idx]
                print(f"\n🚀 Applicazione profilo '{prof['name']}'...")
                set_bands_miononno(client, prof["primary"], prof.get("secondary", []), silent=False, update_target=True)
                do_st = input("\nVuoi fare uno Speedtest & Bufferbloat su questo profilo? [s/n]: ").strip().lower()
                if do_st == "s":
                    res = run_speedtest(client, label=prof["name"], save_to_db=True)
                    profiles[idx]["last_dl"] = res["download"]
                    profiles[idx]["last_grade"] = res["grade"]
                    save_profiles(profiles)
                break
            else:
                print("❌ Numero profilo non valido.")
        else:
            print("❌ Scelta non valida.")


def bts_radar_scan(client):
    """Scansiona tutte le bande per rilevare quante e quali BTS (eNB ID / PCI) sono captate e salva nel DB."""
    current_mode = client.net.net_mode()
    prev_lteband = current_mode.get("LTEBand", "7FFFFFFFFFFFFFFF")
    prev_netmode = current_mode.get("NetworkMode", NetworkModeEnum.MODE_AUTO)
    op_name, _ = get_operator_info(client)

    print("\n" + "=" * 68)
    print(f"🛰️  RADAR BTS & CELLE CAPTATE IN QUESTA DIREZIONE ({op_name})")
    print("=" * 68)
    print("Scansione di tutte le bande supportate dal B535-232 (circa 30 secondi)...")

    detected_bts = {}

    for band in sorted(LTE_BANDS.keys()):
        print(f"• Scansione B{band:<2} ({LTE_BANDS[band].split('(')[1][:-1]}) ... ", end="", flush=True)
        try:
            band_hex = bands_to_hex([band])
            client.net.set_net_mode(
                lteband=band_hex,
                networkband="3FFFFFFF",
                networkmode=NetworkModeEnum.MODE_4G_ONLY,
            )
            time.sleep(3.5)
            signal = client.device.signal()
            actual_band = str(signal.get("band", ""))

            if actual_band == str(band):
                enbid, sector = get_enbid_and_sector(signal.get("cell_id", ""))
                pci = str(signal.get("pci", "N/D"))
                rsrp_str = signal.get("rsrp", "N/D")
                rsrp_val = parse_metric(rsrp_str)
                sinr_str = signal.get("sinr", "N/D")
                nei = str(signal.get("nei_cellid", "")).strip()

                print(f"agganciata BTS eNB {enbid} | Sett. {sector} | PCI {pci} | RSRP {rsrp_str}")

                if enbid is not None:
                    if enbid not in detected_bts:
                        detected_bts[enbid] = {
                            "bands": [],
                            "sectors": set(),
                            "pcis": set(),
                            "best_rsrp": -999.0,
                            "nei": set(),
                        }
                    detected_bts[enbid]["bands"].append(f"B{band} ({rsrp_str}, SINR {sinr_str})")
                    if sector is not None:
                        detected_bts[enbid]["sectors"].add(str(sector))
                    if pci != "N/D":
                        detected_bts[enbid]["pcis"].add(pci)
                    if rsrp_val > detected_bts[enbid]["best_rsrp"]:
                        detected_bts[enbid]["best_rsrp"] = rsrp_val
                    if nei:
                        detected_bts[enbid]["nei"].add(f"B{band}: {nei}")
            else:
                print("nessun segnale agganciato")
        except Exception as e:
            print(f"errore ({e})")

    restore_previous_state(client, prev_lteband, prev_netmode)

    print("\n" + "=" * 72)
    print(f"📊 RIEPILOGO BTS RILEVATE IN QUESTA DIREZIONE: {len(detected_bts)} BTS DISTINTE")
    print("=" * 72)

    if not detected_bts:
        print("❌ Nessuna BTS rilevata durante la scansione.")
        return

    sorted_bts = sorted(detected_bts.items(), key=lambda x: x[1]["best_rsrp"], reverse=True)
    db_bts_list = []

    for idx, (enbid, info) in enumerate(sorted_bts, 1):
        settori = ", ".join(sorted(info["sectors"])) if info["sectors"] else "N/D"
        pcis = ", ".join(sorted(info["pcis"])) if info["pcis"] else "N/D"
        bande_dettaglio = " | ".join(info["bands"])
        print(f"\n{idx}. BTS eNB ID: {enbid}  (Miglior RSRP: {info['best_rsrp']:.1f} dBm)")
        print(f"   • Settori captati : {settori}")
        print(f"   • PCI rilevati    : {pcis}")
        print(f"   • Bande agganciate: {bande_dettaglio}")
        if info["nei"]:
            print(f"   • Celle vicine    : {' ; '.join(info['nei'])}")
        print(f"   • Mappa LTE Italy : https://lteitaly.it/it/internal/map.php#bts={enbid}")

        db_bts_list.append({
            "enbid": enbid,
            "miglior_rsrp_dbm": info["best_rsrp"],
            "settori": sorted(list(info["sectors"])),
            "pci": sorted(list(info["pcis"])),
            "bande": info["bands"],
            "celle_vicine": sorted(list(info["nei"])),
        })

    append_test_record(
        "Radar BTS",
        f"Rilevate {len(db_bts_list)} BTS (Migliore: eNB {sorted_bts[0][0]} @ {sorted_bts[0][1]['best_rsrp']:.1f} dBm)",
        db_bts_list,
    )

    print("\n" + "-" * 72)
    print("ℹ️ Nota Cell Lock: il Huawei B535-232 non supporta il blocco fisico del PCI/eNB via software.")
    print("   Per restare agganciato solo alla BTS desiderata, blocca la banda esclusiva di quella BTS")
    print("   (es. B7 o B3) oppure orienta l'antenna esterna direzionale verso il settore indicato.")
    print("=" * 72)


def scan_real_bts_bands(client, target_enbid):
    """Scansiona le bande supportate dal B535 per rilevare quali sono realmente attive sulla BTS."""
    print(f"\n🔎 Scansione reale delle bande attive sulla BTS (eNB ID {target_enbid})...")
    active_bands = []

    for band in sorted(LTE_BANDS.keys()):
        print(f"   • Controllo B{band:<2} ({LTE_BANDS[band].split('(')[1][:-1]}) ... ", end="", flush=True)
        try:
            band_hex = bands_to_hex([band])
            client.net.set_net_mode(
                lteband=band_hex,
                networkband="3FFFFFFF",
                networkmode=NetworkModeEnum.MODE_4G_ONLY,
            )
            time.sleep(3.5)
            signal = client.device.signal()
            actual_band = str(signal.get("band", ""))
            enbid, _ = get_enbid_and_sector(signal.get("cell_id", ""))
            rsrp = signal.get("rsrp", "N/D")

            if actual_band == str(band) and enbid == target_enbid:
                print(f"ATTIVA ✅ (RSRP: {rsrp})")
                active_bands.append(band)
            elif actual_band == str(band):
                print(f"Altra BTS ⚠️ (eNB {enbid}, RSRP: {rsrp})")
            else:
                print("Non ricevuta ❌")
        except Exception:
            print("Errore ❌")

    return active_bands


def manual_energy_saving_check(client):
    """Verifica manuale anti-risparmio energetico e auto-healing connessione."""
    print("\n🔍 Verifica stato celle e risparmio energetico BTS in corso...")
    signal = client.device.signal()
    status = client.monitoring.status()
    net_mode = client.net.net_mode()

    current_band = str(signal.get("band", ""))
    is_4g_plus = status.get("CurrentNetworkTypeEx", "") == "1011"
    unlocked_bands = get_unlocked_bands_list(net_mode.get("LTEBand", ""))
    enbid, sector = get_enbid_and_sector(signal.get("cell_id", ""))

    print(f"• eNB ID attuale   : {enbid} (Settore {sector})")
    print(f"• Banda Primaria   : B{current_band}")
    print(f"• Bande sbloccate  : {unlocked_bands if unlocked_bands else 'AUTO'}")
    print(f"• Stato 4G+ (CA)   : {'ATTIVO ✅' if is_4g_plus else 'NON ATTIVO ⚠️'}")

    needs_healing = False
    reason = ""

    if len(unlocked_bands) > 1 and not is_4g_plus:
        needs_healing = True
        reason = "Hai più bande abilitate ma il 4G+ risulta spento (possibile risparmio energetico BTS)."
    elif TARGET_COMBO["primary"] and str(TARGET_COMBO["primary"]) != current_band:
        needs_healing = True
        reason = f"La banda primaria è scivolata da B{TARGET_COMBO['primary']} a B{current_band}."
    elif not unlocked_bands and not is_4g_plus and current_band in ["20", "8"]:
        needs_healing = True
        reason = f"Sei agganciato solo su B{current_band} senza 4G+ (tipico blocco da risparmio energetico)."

    if not needs_healing:
        print("\n✅ Tutto regolare: la BTS risponde correttamente e non risultano celle bloccate!")
        append_test_record(
            "Check Risparmio Energetico",
            f"Regolare (B{current_band}, {'4G+' if is_4g_plus else '4G'}, eNB {enbid})",
            {"esito": "Regolare", "enbid": enbid, "banda": current_band, "ca_attiva": is_4g_plus},
        )
        return

    print(f"\n⚠️ ANOMALIA RILEVATA: {reason}")
    scelta = input("Vuoi avviare il ripristino (riavvio dati + riaggancio bande)? [s/n]: ").strip().lower()
    if scelta != "s":
        return

    print("\n⏳ [1/2] Riavvio connessione dati mobile per forzare il refresh sulla BTS...")
    client.dial_up.set_mobile_dataswitch(0)
    time.sleep(3)
    client.dial_up.set_mobile_dataswitch(1)
    time.sleep(4)

    prim = TARGET_COMBO["primary"]
    secs = TARGET_COMBO["secondary"]

    if not prim and len(unlocked_bands) >= 2:
        priority = [7, 3, 1, 38, 40, 28, 20, 8]
        ordered = [b for b in priority if b in unlocked_bands]
        prim = ordered[0]
        secs = ordered[1:]

    if prim:
        print(f"⏳ [2/2] Riapplico forzatura Miononno su B{prim} + {secs}...")
        set_bands_miononno(client, prim, secs, silent=True)
    else:
        print("⏳ [2/2] Attendo stabilizzazione rete in modalità AUTO...")
        time.sleep(3)

    new_status = client.monitoring.status()
    new_signal = client.device.signal()
    new_ca = new_status.get("CurrentNetworkTypeEx", "") == "1011"

    print("\n--- ESITO RIPRISTINO ---")
    if new_ca:
        esito_str = f"Ripristinato 4G+ su B{new_signal.get('band')}"
        print(f"🎉 Ripristino riuscito! Il 4G+ è tornato ATTIVO su B{new_signal.get('band')}.")
    else:
        esito_str = f"4G+ ancora spento (B{new_signal.get('band')})"
        print(f"ℹ️ Il router è su B{new_signal.get('band')} ma il 4G+ resta spento: l'operatore sta ancora tenendo spente le celle secondarie sulla BTS.")

    append_test_record(
        "Check Risparmio Energetico",
        f"Anomalia: {reason} -> {esito_str}",
        {"anomalia": reason, "esito": esito_str, "enbid": enbid, "ca_ripristinata": new_ca},
    )
    show_status(client)


def auto_test_combinations(client, combos, prev_lteband, prev_netmode):
    """Testa una lista di tuple (primaria, [secondarie]), salva nel DB e ripristina se 'n'."""
    print(f"\n🧪 Avvio Auto-Test su {len(combos)} combinazioni (circa {len(combos)*9} secondi)...")
    results = []

    for idx, (prim, secs) in enumerate(combos, 1):
        combo_name = f"B{prim}" + (f"+{'+'.join([f'B{s}' for s in secs])}" if secs else "")
        print(f"[{idx}/{len(combos)}] Test {combo_name:<8} ...", end="", flush=True)

        try:
            set_bands_miononno(client, prim, secs, silent=True, update_target=False)
            signal = client.device.signal()
            status = client.monitoring.status()

            actual_band = str(signal.get("band", ""))
            is_ca = status.get("CurrentNetworkTypeEx", "") == "1011"
            rsrp = parse_metric(signal.get("rsrp"))
            rsrq = parse_metric(signal.get("rsrq"))
            sinr = parse_metric(signal.get("sinr"))
            enbid, _ = get_enbid_and_sector(signal.get("cell_id", ""))

            if actual_band == str(prim):
                results.append({
                    "combo": combo_name,
                    "prim": prim,
                    "secs": secs,
                    "ca": "4G+" if is_ca else "4G",
                    "rsrp": rsrp,
                    "rsrq": rsrq,
                    "sinr": sinr,
                    "enbid": str(enbid) if enbid else "N/D",
                })
                print(f" OK ({'4G+' if is_ca else '4G'} | SINR: {sinr} dB | RSRP: {rsrp} dBm)")
            else:
                print(f" Saltato (agganciato a B{actual_band})")
        except Exception as e:
            print(f" Errore ({e})")

    if not results:
        print("\n❌ Nessuna combinazione valida trovata.")
        restore_previous_state(client, prev_lteband, prev_netmode)
        return

    results.sort(key=lambda x: (x["sinr"], x["ca"] == "4G+", x["rsrp"]), reverse=True)

    best = results[0]
    append_test_record(
        "Confronto Combinazioni Bande",
        f"Migliore: {best['combo']} ({best['ca']} | SINR {best['sinr']} dB | RSRP {best['rsrp']} dBm)",
        results,
    )

    print("\n" + "=" * 70)
    print("🏆 CLASSIFICA COMBINAZIONI (Ordinate per MIGLIOR SINR)")
    print("=" * 70)
    print(f"{'Pos':<4} {'Combo':<12} {'Stato':<6} {'SINR':<11} {'RSRP':<12} {'RSRQ':<10} {'eNB ID'}")
    print("-" * 70)
    for i, r in enumerate(results, 1):
        print(f"{i:<4} {r['combo']:<12} {r['ca']:<6} {r['sinr']:<6.1f} dB   {r['rsrp']:<7.1f} dBm  {r['rsrq']:<6.1f} dB  {r['enbid']}")
    print("=" * 70)

    scelta = input(f"\nVuoi applicare la combinazione con SINR migliore ({best['combo']})? [s/n]: ").strip().lower()
    if scelta == "s":
        set_bands_miononno(client, best["prim"], best["secs"], silent=False, update_target=True)
    else:
        restore_previous_state(client, prev_lteband, prev_netmode)


def view_tests_database():
    """Mostra lo storico dei test salvati in database_test_bts.json."""
    db = load_json_list(TESTS_DB_FILE)
    print("\n" + "=" * 76)
    print("📚 DATABASE STORICO DEI TEST")
    print(f"   File: {TESTS_DB_FILE}")
    print("=" * 76)

    if not db:
        print("   (Nessun test salvato nel database al momento)")
        print("=" * 76)
        return

    recent = list(reversed(db[-15:]))
    for idx, entry in enumerate(recent, 1):
        print(f"{idx:>2}. [{entry.get('timestamp', 'N/D')}] {entry.get('tipo_test', 'Test')}")
        print(f"    -> {entry.get('riepilogo', '')}")

    print("-" * 76)
    print(f"Totale test salvati nel file: {len(db)}")
    sub = input("Premi INVIO per tornare al menu oppure digita 'svuota' per cancellare lo storico: ").strip().lower()
    if sub == "svuota":
        save_json_list(TESTS_DB_FILE, [])
        print("🗑️ Database dei test svuotato.")


def live_monitor(client, interval=2):
    """Loop continuo in tempo reale con picchi massimi, barre colorate e avviso sonoro."""
    print(f"\n🔄 Avvio monitoraggio LIVE ogni {interval}s. Premi CTRL+C per tornare al menu...")
    time.sleep(1.5)

    # Codici ANSI per i colori nel terminale
    GREEN = "\033[92m"
    RESET = "\033[0m"

    # Soglie per definire un segnale "Ottimo"
    OPTIMAL_RSRP = -80.0
    OPTIMAL_SINR = 20.0

    # Picchi massimi della sessione
    max_rsrp = -999.0
    max_sinr = -999.0

    # Pulisce lo schermo una sola volta e nasconde il cursore
    clear_screen()
    sys.stdout.write("\033[?25l")
    sys.stdout.flush()

    try:
        while True:
            # Torna in alto senza cancellare lo schermo
            sys.stdout.write("\033[H")

            signal = client.device.signal()
            status = client.monitoring.status()
            net_mode = client.net.net_mode()
            op_name, plmn = get_operator_info(client)

            band_id = signal.get("band", "N/D")
            try:
                band_name = LTE_BANDS.get(int(band_id), f"Banda {band_id}")
            except (TypeError, ValueError):
                band_name = str(band_id)

            network_type = status.get("CurrentNetworkTypeEx", "")
            is_4g_plus = "Sì (4G+ / CA attiva)" if network_type == "1011" else "No (Solo 4G)"
            allowed_bands = hex_to_bands(net_mode.get("LTEBand", ""))
            enbid, sector = get_enbid_and_sector(signal.get("cell_id", ""))
            enbid_str = f"{enbid} (Settore {sector})" if enbid is not None else "N/D"
            nei_cells = signal.get("nei_cellid", "")

            rsrp_val = parse_metric(signal.get("rsrp"))
            sinr_val = parse_metric(signal.get("sinr"))

            # Aggiorna i picchi massimi registrati
            if rsrp_val > -999.0 and rsrp_val > max_rsrp:
                max_rsrp = rsrp_val
            if sinr_val > -999.0 and sinr_val > max_sinr:
                max_sinr = sinr_val

            max_rsrp_str = f"Max: {max_rsrp:.0f} dBm" if max_rsrp > -999.0 else "Max: N/D"
            max_sinr_str = f"Max: {max_sinr:.0f} dB" if max_sinr > -999.0 else "Max: N/D"

            # Evita di considerare ottimi i valori non disponibili
            is_rsrp_opt = rsrp_val > -999.0 and rsrp_val >= OPTIMAL_RSRP
            is_sinr_opt = sinr_val > -999.0 and sinr_val >= OPTIMAL_SINR

            # Barre verdi al raggiungimento dei valori ottimali
            raw_rsrp_bar = make_bar(rsrp_val, -115, -75)
            rsrp_bar = f"{GREEN}{raw_rsrp_bar}{RESET}" if is_rsrp_opt else raw_rsrp_bar

            raw_sinr_bar = make_bar(sinr_val, 0, 25)
            sinr_bar = f"{GREEN}{raw_sinr_bar}{RESET}" if is_sinr_opt else raw_sinr_bar

            # Avviso sonoro: doppio beep se entrambi i valori sono ottimali
            beep = ""
            if is_rsrp_opt and is_sinr_opt:
                beep = "\a\a"
                status_banner = f"{GREEN}🎯 SEGNALE OTTIMO (RSRP & SINR al top!){RESET}   "
            elif is_rsrp_opt or is_sinr_opt:
                beep = "\a"
                status_banner = f"{GREEN}✨ Ottimo livello raggiunto!{RESET}              "
            else:
                status_banner = "In ricerca miglior puntamento...        "

            op_full = f"{op_name} ({plmn})" if plmn else op_name
            cell_pci = f"{signal.get('cell_id', 'N/D')} / {signal.get('pci', 'N/D')}"
            bw_str = f"DL {signal.get('dlbandwidth', 'N/D')} / UL {signal.get('ulbandwidth', 'N/D')}"
            freq_str = f"{signal.get('dlfrequency', 'N/D')} / {signal.get('ulfrequency', 'N/D')}"
            now_str = datetime.now().strftime("%H:%M:%S")

            lines = [
                "=" * 74,
                f"📡 MONITORAGGIO LIVE HUAWEI B535-232  [Aggiornato: {now_str}]",
                "=" * 74,
                f"• Operatore        : {op_full:<48}",
                f"• Banda Primaria   : {band_name:<48}",
                f"• Aggregazione     : {is_4g_plus:<48}",
                f"• Bande Abilitate  : {allowed_bands:<48}",
                f"• eNB ID (BTS)     : {enbid_str:<48}",
                f"• Cell ID / PCI    : {cell_pci:<48}",
                f"• Celle Adiacenti  : {(nei_cells if nei_cells else 'Nessuna'):<48}",
                f"• Larghezza Banda  : {bw_str:<48}",
                "-" * 74,
                f"• RSRP (Potenza)   : {str(signal.get('rsrp', 'N/D')):<8} {rsrp_bar}  ({max_rsrp_str:<12}) [Ottimo >= -80]",
                f"• RSRQ (Qualità)   : {str(signal.get('rsrq', 'N/D')):<48} [Ottimo >= -10]",
                f"• SINR (Rumore)    : {str(signal.get('sinr', 'N/D')):<8} {sinr_bar}  ({max_sinr_str:<12}) [Ottimo >= 20]",
                f"• RSSI             : {str(signal.get('rssi', 'N/D')):<48}",
                f"• Frequenze DL/UL  : {freq_str:<48}",
                "-" * 74,
                f"• Stato Puntamento : {status_banner}",
                "=" * 74,
                "\n[LIVE] Puntamento antenna attivo. Premi CTRL+C per tornare al menu."
            ]

            sys.stdout.write(beep + "\n".join(lines) + "\n")
            sys.stdout.flush()
            time.sleep(interval)

    except KeyboardInterrupt:
        print("\n\n⏹️ Monitoraggio live interrotto.")
    finally:
        # Ripristina sempre la visibilità del cursore all'uscita
        sys.stdout.write("\033[?25h")
        sys.stdout.flush()


def main():
    saved_profiles = load_profiles()
    if saved_profiles:
        TARGET_COMBO["primary"] = saved_profiles[0]["primary"]
        TARGET_COMBO["secondary"] = saved_profiles[0].get("secondary", [])

    print(f"📁 Cartella salvataggio file dati: {DATA_DIR}")

    url = f"http://{USERNAME}:{PASSWORD}@{ROUTER_IP}/"
    try:
        with Connection(url) as connection:
            client = Client(connection)
            show_status(client)

            while True:
                print("\n--- MENU AZIONI HUAWEI B535-232 ---")
                print("1. Aggiorna valori segnale")
                print("2. Imposta Banda Primaria + Secondaria (Miononno)")
                print("3. Imposta Bande in AUTO")
                print("4. Check Anti-Risparmio Energetico (Verifica & Ripristino celle)")
                print("5. Auto-Test combinazioni (Trova miglior SINR)")
                print("6. Monitoraggio LIVE continuo (Puntamento antenna)")
                print("7. Radar BTS (Scopri quante/quali BTS e celle ci sono in questa direzione)")
                print("8. Profili Rapidi BTS (Salva / Carica / Confronta profili)")
                print("9. Speedtest Ookla Italia & Bufferbloat (Ping Idle, Ping DL, Ping UL, Mbps)")
                print("10. Consulta Database Storico dei Test")
                print("0. Esci")

                scelta = input("\nScegli un'opzione: ").strip()

                if scelta == "1":
                    show_status(client)
                elif scelta == "2":
                    print("\nBande disponibili: 1, 3, 7, 8, 20, 28, 38, 40")
                    try:
                        p_band = int(input("Inserisci la Banda PRIMARIA (es. 3): ").strip())
                        s_input = input("Inserisci le Bande SECONDARIE separate da + (es. 1+20, invio per nessuna): ").strip()
                        s_bands = [int(x.strip()) for x in s_input.split("+") if x.strip()] if s_input else []
                        set_bands_miononno(client, p_band, s_bands)
                    except ValueError:
                        print("❌ Errore: inserisci solo numeri validi per le bande.")
                elif scelta == "3":
                    set_auto_bands(client)
                elif scelta == "4":
                    manual_energy_saving_check(client)
                elif scelta == "5":
                    current_mode = client.net.net_mode()
                    prev_lteband = current_mode.get("LTEBand", "7FFFFFFFFFFFFFFF")
                    prev_netmode = current_mode.get("NetworkMode", NetworkModeEnum.MODE_AUTO)

                    signal = client.device.signal()
                    enbid, _ = get_enbid_and_sector(signal.get("cell_id", ""))
                    op_name, _ = get_operator_info(client)

                    print("\nScegli come individuare le bande della tua BTS:")
                    print(f"a) Scansione REALE della BTS attuale (eNB {enbid} - {op_name}) + Test combinazioni")
                    print("b) Rapido (le 6 coppie più comuni: B3+B1, B3+B20, B1+B3, B1+B20, B7+B3, B7+B1)")
                    print("c) Manuale (inserisci tu le bande lette su LTE Italy)")
                    sub = input("Scelta [a/b/c]: ").strip().lower()

                    if sub == "a":
                        if enbid is None:
                            print("❌ Impossibile rilevare l'eNB ID attuale.")
                        else:
                            print(f"ℹ️ Link verifica manuale LTE Italy: https://lteitaly.it/it/internal/map.php#bts={enbid}")
                            real_bands = scan_real_bts_bands(client, enbid)
                            if len(real_bands) >= 2:
                                print(f"\n✅ Bande reali rilevate sulla BTS {enbid}: {['B'+str(b) for b in real_bands]}")
                                combos = [(p, [s]) for p in real_bands for s in real_bands if p != s]
                                auto_test_combinations(client, combos, prev_lteband, prev_netmode)
                            elif len(real_bands) == 1:
                                print(f"\nℹ️ Rilevata una sola banda attiva (B{real_bands[0]}) su questa BTS: impossibile aggregare 4G+.")
                                restore_previous_state(client, prev_lteband, prev_netmode)
                            else:
                                print("\n❌ Nessuna banda rilevata su questa BTS.")
                                restore_previous_state(client, prev_lteband, prev_netmode)
                    elif sub == "b":
                        combos = [(3, [1]), (3, [20]), (1, [3]), (1, [20]), (7, [3]), (7, [1])]
                        auto_test_combinations(client, combos, prev_lteband, prev_netmode)
                    elif sub == "c":
                        if enbid:
                            print(f"ℹ️ Puoi consultare la tua BTS su LTE Italy: https://lteitaly.it/it/internal/map.php#bts={enbid}")
                        raw = input("Inserisci le bande della tua BTS separate da virgola (es. 1,3,20): ")
                        try:
                            b_list = [int(x.strip()) for x in raw.split(",") if x.strip()]
                            if len(b_list) < 2:
                                print("❌ Inserisci almeno 2 bande per testare le combinazioni.")
                            else:
                                combos = [(p, [s]) for p in b_list for s in b_list if p != s]
                                auto_test_combinations(client, combos, prev_lteband, prev_netmode)
                        except ValueError:
                            print("❌ Formato non valido.")
                elif scelta == "6":
                    live_monitor(client, interval=2)
                elif scelta == "7":
                    bts_radar_scan(client)
                elif scelta == "8":
                    manage_quick_profiles(client)
                elif scelta == "9":
                    run_speedtest(client)
                elif scelta == "10":
                    view_tests_database()
                elif scelta == "0":
                    print("Uscita...")
                    break
                else:
                    print("Opzione non valida.")

    except Exception as e:
        print(f"Errore di connessione: {e}")


if __name__ == "__main__":
    main()
