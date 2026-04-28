import ctypes, os, struct, math, random

_lib_path = os.path.join(os.path.dirname(__file__), 'liblora.so')
_lora = ctypes.CDLL(_lib_path)

c_uint8_ptr = ctypes.POINTER(ctypes.c_uint8)

_lora.InitLoRa.argtypes        = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
_lora.SetModemConfig.argtypes  = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
_lora.SetFrequency.argtypes    = [ctypes.c_uint32]
_lora.SendPacketC.argtypes     = [c_uint8_ptr, ctypes.c_int]
_lora.ReceivePacketC.argtypes  = [c_uint8_ptr, ctypes.c_int]
_lora.ReceivePacketC.restype   = ctypes.c_int
_lora.SetRxMode.argtypes       = []
_lora.CheckDio0.argtypes       = []
_lora.CheckDio0.restype        = ctypes.c_int
_lora.GetPktSnr.argtypes       = []
_lora.GetPktSnr.restype        = ctypes.c_float
_lora.GetPktRssi.argtypes      = []
_lora.GetPktRssi.restype       = ctypes.c_int
_lora.GetValidPacketCount.argtypes = []
_lora.GetValidPacketCount.restype  = ctypes.c_int
_lora.SetFhssTable.argtypes    = [ctypes.POINTER(ctypes.c_uint32), ctypes.c_int]
_lora.SetFhssPeriod.argtypes   = [ctypes.c_uint8]
_lora.SetFhssBaseIndex.argtypes= [ctypes.c_int]
_lora.GetMetrics.argtypes      = [ctypes.POINTER(ctypes.c_uint32),
                                   ctypes.POINTER(ctypes.c_uint32)]
# --- Mapeamento das funções (Devem ser IDÊNTICAS ao .c) ---
_lora.ClearIrqFlags.argtypes = []
_lora.ClearIrqFlags.restype = None

_lora.SetSleepMode.argtypes = []    # Note o S e M maiúsculos
_lora.SetSleepMode.restype = None

_lora.SetStandbyMode.argtypes = []  # Note o S e M maiúsculos
_lora.SetStandbyMode.restype = None

# --- Funções Python para uso no Node/Gateway ---
def clear_irq_flags():
    _lora.ClearIrqFlags()

def set_sleep_mode():
    _lora.SetSleepMode()

def set_standby_mode():
    _lora.SetStandbyMode()

try:
    _current_hop_idx_ptr = ctypes.c_int.in_dll(_lora, "current_hop_idx")
    _has_hop_idx_export  = True
except:
    _has_hop_idx_export  = False
    
BW_125 = 0; BW_250 = 1; BW_500 = 2
CR_4_5 = 1; CR_4_6 = 2; CR_4_7 = 3; CR_4_8 = 4


FLAG_SYN        = 0x01
FLAG_ACK        = 0x03
FLAG_SYN_ACK    = 0x04
FLAG_FIN        = 0x06
# FLAG_FIN_ACK    = 0x07
FLAG_DATA = 0x0A
FLAG_BVACK  = 0x0B

RX_CRC_ERROR = "CRC_ERROR"

class PacketHeader(ctypes.Structure):
    _pack_   = 1
    _fields_ = [
        ("dest_eui",     ctypes.c_uint32),
        ("src_eui",      ctypes.c_uint32),
        ("service_num",  ctypes.c_uint8),
        ("seq_num",      ctypes.c_uint16),
        ("flag",         ctypes.c_uint8),
        ("payload_size", ctypes.c_uint8),
        ("batch_size",   ctypes.c_uint8),
        ("checksum",     ctypes.c_uint16),
    ]

HEADER_SIZE = ctypes.sizeof(PacketHeader)

def clear_irq_flags():
    _lora.ClearIrqFlags()

# ---------------------------------------------------------------------------
#  Cálculo de Tempo no Ar (LoRa SX127x)
# ---------------------------------------------------------------------------
def calcular_toa_ms(sf, bw_hz, payload_total_bytes,cr=1):
    """
    Calcula o ToA real em ms para SF/BW/payload dados.
    Usa LDRO (Low Data Rate Optimization) quando T_sym > 16ms.
    """
    tsym  = (2 ** sf) / bw_hz * 1000.0          # ms por símbolo
    t_pre = (16 + 4.25) * tsym                    # preâmbulo padrão (8 símbolos)
    ldro  = 1 if tsym > 16.0 else 0
    num   = 8 * payload_total_bytes - 4 * sf + 28 + 16
    den   = 4 * (sf - 2 * ldro)
    n_sym = 8 + max(math.ceil(num / den) * (4+ cr), 0)
    return t_pre + n_sym * tsym


def calcular_payload_max(sf, bw_hz, toa_limit_ms=390.0):
    max_bytes = 255 - HEADER_SIZE
    
    if not toa_limit_ms:
        return max_bytes

    low = 1
    high = max_bytes
    melhor = 1

    while low <= high:
        mid = (low + high) // 2
        
        toa = calcular_toa_ms(sf, bw_hz, mid + HEADER_SIZE)

        if toa <= toa_limit_ms:
            melhor = mid      # válido → tenta aumentar
            low = mid + 1
        else:
            high = mid - 1    # inválido → tenta menor

    return melhor

def verificar_anatel(sf, bw_hz, payload_bytes):

    LIMITE_ANATEL_MS = 400.0
    # Verifica o menor pacote possível — se já for ilegal, a config é inviável
    toa_min = calcular_toa_ms(sf, bw_hz, HEADER_SIZE + 1)
    if toa_min > LIMITE_ANATEL_MS:
        regra = "BW < 250kHz" if bw_hz < 250000 else "BW ≥ 250kHz"
        msg = (f"\n[!] ERRO FATAL: SF{sf}/BW{bw_hz//1000}kHz É FISICAMENTE ILEGAL PELA ANATEL [!]\n"
               f"--> Regra: {regra} — ToA máximo = 400 ms\n"
               f"    ToA mínimo possível (1 byte de payload) = {toa_min:.1f} ms\n"
               f"    Não é possível enviar NENHUM pacote nessa configuração.\n"
               f"SOLUÇÕES: use BW maior (ex: --bw 250000) ou SF menor.\n")
        return False, msg

    toa_ms = calcular_toa_ms(sf, bw_hz, payload_bytes)
    if toa_ms > LIMITE_ANATEL_MS:
        regra = "BW < 250kHz (Art. 3º, I, 'a')" if bw_hz < 250000 else "BW ≥ 250kHz (Art. 3º, II, 'a')"
        msg = (f"\n[!] ERRO: PACOTE VIOLA REGRAS DA ANATEL [!]\n"
               f"--> Regra Violada: {regra}\n"
               f"ToA do pacote = {toa_ms:.1f} ms  (limite legal = 400.0 ms)\n"
               f"SOLUÇÃO: Reduza o SF, aumente a BW, ou reduza o payload.\n")
        return False, msg
    return True, "OK"


def obter_pool_frequencias(bw_hz, canais_bloqueados=None):
    """
    Gera a lista de frequências possíveis, excluindo qualquer canal
    que sobreponha a lista de canais bloqueados.
    """
    if canais_bloqueados is None:
        canais_bloqueados = []
        
    f1_start, f1_end = 902_000_000, 907_500_000
    f2_start, f2_end = 915_000_000, 928_000_000
    
    pool = []
    margem = bw_hz // 2  
    passo = bw_hz 

    # Checar se a frequência colide com algum bloqueio
    def esta_bloqueado(freq):
        return any(abs(freq - b) < bw_hz for b in canais_bloqueados)

    # Preenche a Faixa 1 (902.0 a 907.5 MHz)
    freq_atual = f1_start + margem
    while freq_atual + margem <= f1_end:
        if not esta_bloqueado(freq_atual):
            pool.append(int(freq_atual))
        freq_atual += passo

    # Preenche a Faixa 2 (915.0 a 928.0 MHz)
    freq_atual = f2_start + margem
    while freq_atual + margem <= f2_end:
        if not esta_bloqueado(freq_atual):
            pool.append(int(freq_atual))
        freq_atual += passo
        
    return pool

def calcular_rrm(img_size, sf, bw_hz, modo_fhss, canais_bloqueados=None):
   
    
   
    if not modo_fhss:
        P_final = 255 - HEADER_SIZE #  239 bytes 
        toa_s = calcular_toa_ms(sf, bw_hz, P_final + HEADER_SIZE) / 1000.0
        return P_final, 1, toa_s * 1000.0, 0.01 * toa_s
    
     # 1. Limites Físicos e Legais
    P_max_teorico = calcular_payload_max(sf, bw_hz, 390.0)

    # Configuração de Canais (Anatel)
    C_min = 35 if bw_hz < 250000 else 17
    
    
    # Descobre quantos canais fisicamente cabem no espectro após os bloqueios
    pool_disponivel = obter_pool_frequencias(bw_hz, canais_bloqueados)
    
    C_fisico_max = len(pool_disponivel)
    
    # Se os bloqueios deixarem menos canais do que a lei exige, abortamos
    if C_fisico_max < C_min:
        raise ValueError(f"[ERRO] Canais insuficientes! A Anatel exige {C_min}, mas só há {C_fisico_max} disponíveis devido aos bloqueios.")

   
    # BUSCA PELO PAR ÓTIMO (P, C)
    melhor_P = 0
    melhor_C = C_min
    melhor_N = 0
    
    for c_teste in range(C_min, C_fisico_max + 1):
        n_pkts_por_canal = math.ceil((img_size / P_max_teorico) / c_teste)
        n_total_teste = n_pkts_por_canal * c_teste
        
        p_teste = math.ceil(img_size / n_total_teste)
        
        if p_teste > melhor_P:
            melhor_P = p_teste
            melhor_C = c_teste
            melhor_N = n_total_teste
        elif p_teste == melhor_P and c_teste > melhor_C:
            melhor_C = c_teste
            melhor_N = n_total_teste

   
    # FINALIZAÇÃO
  
    P_final = melhor_P
    C_final = melhor_C
    N_final = melhor_N

    toa_s = calcular_toa_ms(sf, bw_hz, P_final + HEADER_SIZE) / 1000.0
    gap_operacional = 0.01 * toa_s 
    
    periodo_legal = 14.0 if bw_hz < 250000 else 7.0
    ciclo_natural = C_final * (toa_s + gap_operacional)
    
    if ciclo_natural >= periodo_legal:
        gap = gap_operacional
    else:
        gap_anatel = (periodo_legal / C_final) - toa_s
        gap = max(gap_operacional, gap_anatel)

    print(f"[OTIMIZADOR] Escolhido: C={C_final}, P={P_final}, Total Pkts={N_final} ({N_final//C_final} por canal)")
    
    return P_final, C_final, toa_s * 1000.0, gap


def gerar_canais_fhss(bw_hz, seed, num_canais, canais_bloqueados=None):
   
    pool_frequencias = obter_pool_frequencias(bw_hz, canais_bloqueados)

    # Proteção caso o otimizador tenha pedido mais canais do que o possível
    if len(pool_frequencias) < num_canais:
        print(f"[!] AVISO: Com os bloqueios atuais, cabem no máximo {len(pool_frequencias)} canais. Ajustando...")
        num_canais = len(pool_frequencias)

    # Distribui a escolha dos canais de forma uniforme na lista "limpa"
    passo_selecao = len(pool_frequencias) / num_canais
    canais_selecionados = [pool_frequencias[int(i * passo_selecao)] for i in range(num_canais)]

    # Seleção determinística baseada no seed
    random.seed(seed)
    random.shuffle(canais_selecionados)
    
    return canais_selecionados


_current_freq = 915_000_000

def init_lora(sf=11, bw=BW_125, cr=CR_4_5, freq=915_000_000):
    global _current_freq
    _current_freq = freq
    _lora.InitLoRa(sf, bw, cr, freq)

def set_config(sf, bw, cr=CR_4_8):  _lora.SetModemConfig(sf, bw, cr)
def set_rx_mode():                  _lora.SetRxMode()
def check_dio0():                   return _lora.CheckDio0()
def get_pkt_snr():                  return _lora.GetPktSnr()
def get_pkt_rssi():                 return _lora.GetPktRssi()
def get_valid_packet_count():       return _lora.GetValidPacketCount()

def set_frequency(freq):
    global _current_freq
    _current_freq = freq
    _lora.SetFrequency(freq)

def get_freq():                     return _current_freq

def set_fhss_table(canais):
    arr = (ctypes.c_uint32 * len(canais))(*canais)
    _lora.SetFhssTable(arr, len(canais))

def set_fhss_period(p):             _lora.SetFhssPeriod(p)
def set_fhss_base_index(idx):       _lora.SetFhssBaseIndex(idx)

def get_current_hop_idx():
    if _has_hop_idx_export:
        return _current_hop_idx_ptr.value
    return 0

def get_metrics(num_canais):
    tx = (ctypes.c_uint32 * 256)()
    rx = (ctypes.c_uint32 * 256)()
    _lora.GetMetrics(tx, rx)
    return list(tx[:num_canais]), list(rx[:num_canais])


#  Pacotes
def criar_header(dest, src, flag, seq, batch, plen=0):
    h = PacketHeader()
    h.dest_eui, h.src_eui, h.flag = dest, src, flag
    h.service_num                  = 1
    h.seq_num                      = seq
    h.payload_size, h.batch_size   = plen, batch
    h.checksum                     = 0
    return h

def _checksum(header_bytes):
    return sum(header_bytes[:-2]) & 0xFFFF

def send_packet(header_obj, payload_bytes=b""):
    raw = bytearray(header_obj)
    struct.pack_into("<H", raw, 14, _checksum(raw))
    pkt = raw + payload_bytes
    buf = (ctypes.c_uint8 * len(pkt)).from_buffer_copy(pkt)
    _lora.SendPacketC(ctypes.cast(buf, c_uint8_ptr), len(pkt))

def receive_packet(timeout_ms=0):
    buf    = (ctypes.c_uint8 * 256)()
    length = _lora.ReceivePacketC(ctypes.cast(buf, c_uint8_ptr), timeout_ms)
    if length == -2: return RX_CRC_ERROR, b""
    if length <= 0:  return None, b""
    data = bytes(buf[:length])
    if len(data) < HEADER_SIZE: return None, b""
    hdr_bytes = data[:HEADER_SIZE]
    hdr = PacketHeader.from_buffer_copy(hdr_bytes)
    if _checksum(hdr_bytes) != hdr.checksum: return None, b""
    return hdr, data[HEADER_SIZE:]
