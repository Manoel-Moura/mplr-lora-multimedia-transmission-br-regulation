import time, os, argparse, math, statistics, sys
import lora_wrapper as lora
import json, random
from datetime import datetime


NODE_EUI         = 0x12345678
GATEWAY_EUI      = 0xAAAAAAAA
FREQ_SINALIZACAO = 915_000_000
WINDOW_SIZE      = 1


#  Métricas de sessão
class SessionMetrics:
    def __init__(self, sf, bw_hz):
        self.sf  = sf
        self.bw  = bw_hz
        self.img_real_size    = 0

        # --- Campos para o JSON ---
        self.seed = 0
        self.payload_size = 0
        self.toa_pkt_ms = 0
        self.ack_timeout = 0
        
        # Tempos
        self.start_time       = 0.0  # Início absoluto (primeira tentativa SYN)
        self.hs_end_time      = 0.0  # Fim do Handshake (SYN-ACK recebido)
        self.tx_start_imagem  = 0.0  # Início envio Pkt 1
        self.tx_end_imagem    = 0.0  # Fim envio último Pkt (antes do Teardown)
        self.end_time         = 0.0  # Fim absoluto (Teardown concluído)
        
        self.tx_time_pure     = 0.0  # Tempo gasto EXCLUSIVAMENTE irradiando RF
        self.rx_time_pure     = 0.0  # Estimativa de tempo em modo RX ouvindo ACKs
        
        # Volumes
        self.bytes_phys_total = 0
        self.pkts_generated   = 0
        self.pkts_unique      = 0
        self.retransmissions  = 0
        self.timeouts         = 0
        
        # Qualidade
        self.canais_uso       = {}
        self.rssi_samples     = []
        self.snr_samples      = []

    @property
    def tempo_total_sessao(self):
        return max(self.end_time - self.start_time, 0.1)
        
    @property
    def tempo_handshake(self):
        if self.hs_end_time > self.start_time:
            return self.hs_end_time - self.start_time
        return 0.0

    @property
    def tempo_transmissao_imagem(self):
        if self.tx_end_imagem > self.tx_start_imagem:
            return self.tx_end_imagem - self.tx_start_imagem
        return 0.1
        
    @property
    def tempo_teardown(self):
        if self.end_time > self.tx_end_imagem:
            return self.end_time - self.tx_end_imagem
        return 0.0

def fmt(val, decimais=2):
    return f"{val:.{decimais}f}"

def gerar_relatorio_cientifico(metrics, modo, n_canais, canais_hz):
    tempo_tx_img            = metrics.tempo_transmissao_imagem
    tempo_total             = metrics.tempo_total_sessao
    metrics.retransmissions = max(0, metrics.pkts_generated - metrics.pkts_unique)
    
    # Cálculos de Vazão
    goodput_bps  = (metrics.img_real_size * 8) / tempo_tx_img if tempo_tx_img > 0 else 0
    goodput_kbps = goodput_bps / 1000.0
    
    throughput_bps  = (metrics.bytes_phys_total * 8) / tempo_tx_img if tempo_tx_img > 0 else 0
    throughput_kbps = throughput_bps / 1000.0
    
    air_rate_bps  = (metrics.bytes_phys_total * 8) / metrics.tx_time_pure if metrics.tx_time_pure > 0 else 0
    air_rate_kbps = air_rate_bps / 1000.0
    
    plr_real = (metrics.retransmissions / max(1, metrics.pkts_generated)) * 100
    eficiencia_mac = (goodput_bps / throughput_bps) * 100 if throughput_bps > 0 else 0
    overhead_tempo = ((tempo_total - metrics.tx_time_pure) / tempo_total) * 100 if tempo_total > 0 else 0

    avg_rssi = statistics.mean(metrics.rssi_samples) if metrics.rssi_samples else 0
    avg_snr  = statistics.mean(metrics.snr_samples) if metrics.snr_samples else 0

    print("\n" + "=" * 65)
    print("                 RELATÓRIO CIENTÍFICO FINAL (NODE)")
    print("=" * 65)
    print(f"LORA: SF{metrics.sf} | BW: {metrics.bw}Hz | MODO: {modo.upper()} INTER-PACKET")
    print("-" * 65)
    print(" >>> ANÁLISE TEMPORAL <<<")
    print(f"  TEMPO TOTAL SESSÃO:        {fmt(tempo_total, 3)} s (Desde 1º SYN até último ACK)")
    print(f"  ├─ Tempo de Handshake:     {fmt(metrics.tempo_handshake, 3)} s")
    print(f"  ├─ Fase de Imagem (Dados): {fmt(tempo_tx_img, 3)} s")
    print(f"  └─ Tempo de Teardown:      {fmt(metrics.tempo_teardown, 3)} s")
    print(f"  Tempo de Rádio TX Puro:    {fmt(metrics.tx_time_pure, 3)} s (Airtime)")
    print(f"  Tempo Estimado RX:         {fmt(metrics.rx_time_pure, 3)} s")
    print(f"  Overhead de Tempo (Idle):  {fmt(overhead_tempo, 1)}% do tempo total")
    print("-" * 65)
    print(" >>> DADOS E VOLUMES <<<")
    print(f"  TAMANHO DA IMAGEM:         {metrics.img_real_size} bytes (Payload Útil)")
    print(f"  BYTES FÍSICOS TOTAIS:      {metrics.bytes_phys_total} bytes (Headers + Retx)")
    print(f"  PKTS GERADOS:              {metrics.pkts_generated} (Únicos: {metrics.pkts_unique} | Retx: {metrics.retransmissions})")
    print(f"  PLR REAL:                  {fmt(plr_real, 1)}%  |  TIMEOUTS JANELA: {metrics.timeouts}")
    print("-" * 65)
    print(" >>> DESEMPENHO E QUALIDADE <<<")
    print(f"  VAZÃO GOODPUT:             {fmt(goodput_bps, 1)} bps ({fmt(goodput_kbps, 2)} kbps)")
    print(f"  THROUGHPUT BRUTO:          {fmt(throughput_bps, 1)} bps ({fmt(throughput_kbps, 2)} kbps)")
    print(f"  TAXA DE AR (Air Rate):     {fmt(air_rate_bps, 1)} bps ({fmt(air_rate_kbps, 2)} kbps)")
    print(f"  EFICIÊNCIA MAC:            {fmt(eficiencia_mac, 1)}%")
    print(f"  SINAL MÉDIO (ACKs):        RSSI {fmt(avg_rssi)} dBm  |  SNR {fmt(avg_snr)} dB")
    print("-" * 65)

    jains_index = 0
    media_uso = 0
    mediana_uso = 0
    desvio_pad = 0

    if modo == "fhss" and canais_hz:
        uso_por_canal = [metrics.canais_uso.get(f, 0) for f in canais_hz]
        total_uso     = sum(uso_por_canal)
        
        media_uso   = statistics.mean(uso_por_canal)
        mediana_uso = statistics.median(uso_por_canal)
        desvio_pad  = statistics.stdev(uso_por_canal) if len(uso_por_canal) > 1 else 0
        
        modas = statistics.multimode(uso_por_canal)
        moda_uso = modas[0] if modas else 0
        
        soma_quadrados = sum(x**2 for x in uso_por_canal)
        jains_index = (total_uso**2) / (n_canais * soma_quadrados) if soma_quadrados > 0 else 0

        print(" >>> USO DE ESPECTRO FHSS <<<")
        print(f"  Canais Ativos: {n_canais} (Carga Simétrica Contínua)")
        print(f"  Ocupação: Média {fmt(media_uso, 1)}ms | Mediana {fmt(mediana_uso, 1)}ms | Desvio Pad {fmt(desvio_pad, 2)}ms")
        print(f"  Jain's Fairness Index: {fmt(jains_index, 4)} (1.0 = Perfeito)")
        print(f"\n  {'Canal':>5}  {'Freq (MHz)':>10}  {'Ocupação TX(ms)':>15}  {'% Uso':>6}")
        
        for i, (freq, ocup) in enumerate(zip(canais_hz, uso_por_canal)):
            pct = (ocup / max(1, total_uso)) * 100
            print(f"  {i:>5}  {freq/1e6:>10.3f}  {ocup:>15.1f}  {pct:>5.1f}%")
    print("=" * 65 + "\n")

    # --- SALVAMENTO EM JSON ---
    save_opt = input("\nDeseja salvar estes dados em JSON? (s/n): ").strip().lower()
    if save_opt == 's':
        data_to_save = {
           "timestamp": datetime.now().isoformat(),
           "configuracao_fisica": {
                "sf": metrics.sf,
                "bw_hz": metrics.bw,
                "modo": modo,
                "seed": metrics.seed,             
                "payload_ajustado_bytes": metrics.payload_size, 
                "toa_pkt_ms": round(metrics.toa_pkt_ms, 3),   
                "ack_timeout_ms": metrics.ack_timeout         
        },
            "analise_temporal": {
                "tempo_total_sessao_s": round(tempo_total, 3),
                "handshake_s": round(metrics.tempo_handshake, 3),
                "fase_dados_s": round(tempo_tx_img, 3),
                "teardown_s": round(metrics.tempo_teardown, 3),
                "tx_puro_airtime_s": round(metrics.tx_time_pure, 3),
                "rx_estimado_s": round(metrics.rx_time_pure, 3),
                "overhead_idle_pct": round(overhead_tempo, 2)
            },
            "volumes_e_perdas": {
                "imagem_util_bytes": metrics.img_real_size,
                "total_fisico_bytes": metrics.bytes_phys_total,
                "pkts_gerados_total": metrics.pkts_generated,
                "pkts_unicos": metrics.pkts_unique,
                "retransmissoes": metrics.retransmissions,
                "plr_real_pct": round(plr_real, 2),
                "timeouts_janela": metrics.timeouts
            },
            "metricas_desempenho": {
                "goodput_bps": round(goodput_bps, 1),
                "goodput_kbps": round(goodput_kbps, 3),
                "throughput_bruto_bps": round(throughput_bps, 1),
                "air_rate_bps": round(air_rate_bps, 1),
                "eficiencia_mac_pct": round(eficiencia_mac, 2),
                "avg_rssi_dbm": round(avg_rssi, 2),
                "avg_snr_db": round(avg_snr, 2)
            }
            
        }
        if modo == "fhss" and canais_hz:
            data_to_save["estatisticas_espectro"] = {
                "num_canais": n_canais,
                "jains_fairness_index": round(jains_index, 5),
                "ocupacao_media_ms": round(media_uso, 2),
                "ocupacao_mediana_ms": round(mediana_uso, 2),
                "ocupacao_desvio_padrao_ms": round(desvio_pad, 2)
            }
        else:
           
            freq_fixa_hz = list(metrics.canais_uso.keys())[0] if metrics.canais_uso else 0
            
            tempo_ocupado_ms = getattr(metrics, 'tx_time_pure', 0) * 1000.0
            
            data_to_save["estatisticas_espectro"] = {
                "num_canais": 1,
                "modo": "Canal Fixo (Sem FHSS)",
                "frequencia_utilizada_mhz": round(freq_fixa_hz / 1e6, 3),
                "ocupacao_total_ms": round(tempo_ocupado_ms, 2)
            }

      
        filename = "teste_SPW_Img50.json"
        logs = []
        if os.path.exists(filename):
            try:
                with open(filename, "r") as f:
                    logs = json.load(f)
            except: pass
        
        logs.append(data_to_save)
        with open(filename, "w") as f:
            json.dump(logs, f, indent=4)
        print(f"[OK] Dados consolidados salvos em: {filename}")

def capturar_foto(metrics):
    img_path = "caminhoDaIamgem"
    if os.path.exists(img_path):
        with open(img_path, "rb") as f:
            bytes_img = f.read()
        print(f"\n[CÂMERA] Imagem real carregada: {img_path}")
    else:
        bytes_img = os.urandom(15000)
        print("\n[CÂMERA] Imagem sintética (15 kB)")
    metrics.img_real_size = len(bytes_img)
    return bytes_img

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--sf',      type=int, default=11)
    parser.add_argument('--bw',      type=int, default=125000)
    parser.add_argument('--no-fhss', action='store_true')
    args = parser.parse_args()

    sf        = args.sf
    bw_hz     = args.bw
    modo_fhss = not args.no_fhss
    modo_str  = "fhss" if modo_fhss else "fixo"

    valido, msg = lora.verificar_anatel(sf, bw_hz, lora.HEADER_SIZE + 1)
    if not valido:
        return print(msg)

    bw_const = lora.BW_125 if bw_hz == 125000 else (lora.BW_250 if bw_hz == 250000 else lora.BW_500)
    lora.init_lora(sf=sf, bw=bw_const)

    m    = SessionMetrics(sf, bw_hz)
    dados = capturar_foto(m) 

    P_ideal, num_canais, toa_pkt_ms, inter_packet_gap = lora.calcular_rrm(
        len(dados), sf, bw_hz, modo_fhss
    )
    total_pkts = math.ceil(len(dados) / P_ideal)
   
    pkts_necessarios = total_pkts
    voltas_completas = math.ceil(pkts_necessarios / num_canais)
    total_pkts = voltas_completas * num_canais

    m.pkts_unique = total_pkts
    padding = (total_pkts * P_ideal) - len(dados)
    dados += b'\x00' * padding

    toa_s           = toa_pkt_ms / 1000.0
    janela_tx_s     = WINDOW_SIZE * (toa_s + inter_packet_gap)
    ack_timeout_ms  = int((janela_tx_s + 3 * (toa_s + inter_packet_gap)) * 1000)
    ack_timeout_ms  = max(ack_timeout_ms, 4000)

    print("\n--- INICIANDO NODE ---")
    print(f"Modo: {modo_str.upper()} | Salto INTER-PACOTE | SF{sf} | BW{bw_hz}Hz")
    print(f"Tamanho Ajustado:  {total_pkts} pkts × {P_ideal}B payload")
    print(f"Canais Dinâmicos:  {num_canais} | ToA/pkt: {toa_pkt_ms:.1f}ms")
    print(f"Intervalo RRM:     {inter_packet_gap*1000:.1f}ms  "
          f"(ciclo/canal: {(toa_s + inter_packet_gap)*num_canais:.1f}s)")
    print(f"Timeout ACK:       {ack_timeout_ms}ms")

    m.payload_size = P_ideal
    m.toa_pkt_ms = toa_pkt_ms
    m.ack_timeout = ack_timeout_ms
    m.start_time = time.time()
    lora.set_frequency(FREQ_SINALIZACAO)
    lora.set_rx_mode()
    lora.set_fhss_base_index(0)

    conectado = False
    canais_banidos_recebidos = [] 
    seed = 0

    
    tamanho_dados = getattr(m, 'img_real_size', len(dados))
    len_bytes = tamanho_dados.to_bytes(4, 'little') 
    pkts_bytes = total_pkts.to_bytes(2, 'little')
    syn_payload = len_bytes + pkts_bytes
  
    for tentativa in range(5):
        print(f"[HS] Enviando SYN (Tentativa {tentativa + 1})...")
        lora.send_packet(
            lora.criar_header(GATEWAY_EUI, NODE_EUI, lora.FLAG_SYN, 0, 0, len(syn_payload)),
            syn_payload
        )
        h, p = lora.receive_packet(timeout_ms= int(toa_pkt_ms * 1.5))
        
        if h and h is not lora.RX_CRC_ERROR and h.flag == lora.FLAG_SYN_ACK:
            
            if len(p) >= 5: # Mínimo: 4 (seed) + 1 (qtd_banidos)
                seed = int.from_bytes(p[0:4], 'little')
                qtd_banidos = p[4]
                

                if modo_fhss:
                    # Verifica se o payload tem tamanho suficiente para conter todas as frequências prometidas
                    if len(p) >= 5 + (qtd_banidos * 4):
                        idx_byte = 5
                        for _ in range(qtd_banidos):
                            freq_banida = int.from_bytes(p[idx_byte : idx_byte+4], 'little')
                            canais_banidos_recebidos.append(freq_banida)
                            idx_byte += 4
                        
                        print(f"[HS] Sincronizado! Seed: {seed}")
                        if qtd_banidos > 0:
                            print(f"[HS] Canais Banidos Pelo Gateway: {[f'{f/1e6:.3f}MHz' for f in canais_banidos_recebidos]}")
                        else:
                            print("[HS] Lista Negra vazia. Todos os canais liberados.")
                            
                        conectado = True
                        m.hs_end_time = time.time()
                        m.seed = seed
                        break
                    else:
                        print(f"[HS] Erro: Payload SYN_ACK truncado. Esperava {5 + qtd_banidos*4} bytes, recebeu {len(p)}.")
                else:
                    #  Lê os 4 bytes da frequência fixa se o FHSS estiver desligado
                    if len(p) >= 9:
                        freq_fixa = int.from_bytes(p[5:9], 'little')
                        print(f"[HS] Sincronizado! Canal Fixo recebido: {freq_fixa/1e6:.3f} MHz")
                        conectado = True
                        m.hs_end_time = time.time()
                        m.seed = seed
                        break
                    
            elif len(p) == 4: 
                seed = int.from_bytes(p[:4], 'little')
                print(f"[HS] Sincronizado (Modo Legado)! Seed: {seed}")
                conectado = True
                m.hs_end_time = time.time()
                m.seed = seed
                break

        backoff = random.uniform(0.5, 2.0)
        print(f"[HS] Aguardando {backoff:.2f}s antes da próxima tentativa...")
        time.sleep(backoff)

    if not conectado:
        print("Falha ao conectar.")
        return

    # -----------------------------------------------------------------------
    # Configuração FHSS
    # -----------------------------------------------------------------------
    canais = []
    if modo_fhss:
        canais = lora.gerar_canais_fhss(bw_hz, seed, num_canais, canais_banidos_recebidos)
        lora.set_fhss_table(canais)
        lora.set_fhss_period(0)
        m.canais_uso = {freq: 0 for freq in canais}
    else:
        # Muda para a frequência exclusiva informada pelo Gateway
        lora.set_fhss_period(0)
        lora.set_frequency(freq_fixa)
        m.canais_uso = {freq_fixa: 0} # Mantém o registro para o relatório

    # -----------------------------------------------------------------------
    # Transmissão por janelas deslizantes
    # -----------------------------------------------------------------------
    fila_pendente    = list(range(1, total_pkts + 1))
    janela_atual     = 1
    idx_start_window = 0
    m.tx_start_imagem = time.time()

    while fila_pendente:

        janela_envio = fila_pendente[:WINDOW_SIZE]
        W            = len(janela_envio)

        print(f"\n--- Janela {janela_atual} | idx_canal_base={idx_start_window} ---")

        if modo_fhss:
            lora.set_fhss_base_index(idx_start_window)

        for i, seq in enumerate(janela_envio):
            offset = (seq - 1) * P_ideal
            chunk  = dados[offset: offset + P_ideal]
            header = lora.criar_header(
                GATEWAY_EUI, NODE_EUI, lora.FLAG_DATA, seq,
                batch=W, plen=len(chunk)
            )

            if modo_fhss:
                hop_idx   = (idx_start_window + i) % len(canais)
                freq_atual = canais[hop_idx]
                print(f" [TX] Pkt {seq:3d}/{total_pkts} | {toa_pkt_ms:.1f}ms "
                      f"| hop={hop_idx} | {freq_atual/1e6:.3f} MHz")
                m.canais_uso[freq_atual] = m.canais_uso.get(freq_atual, 0) + toa_pkt_ms
            else:
                print(f" [TX] Pkt {seq:3d}/{total_pkts} | {toa_pkt_ms:.1f}ms | freq={freq_fixa/1e6:.3f} MHz")

            lora.send_packet(header, chunk)
            m.pkts_generated   += 1
            m.bytes_phys_total += lora.HEADER_SIZE + len(chunk)
            m.tx_time_pure     += toa_s

            if i < W - 1:
                # Se o gap for razoável (> 10ms):  entrar em Sleep
                if inter_packet_gap > 0.010:
                    lora.set_sleep_mode()    # Desliga o rádio
                    print(f"  [ZZZ] Rádio em Sleep por {inter_packet_gap*1000:.1f}ms...", end="\r")
                    time.sleep(inter_packet_gap)
                    lora.set_standby_mode()  # Acorda o rádio para o próximo ciclo
                else:
                    time.sleep(inter_packet_gap)

        idx_ack = (idx_start_window + W) % len(canais) if modo_fhss else 0

        if modo_fhss:
            lora.set_fhss_base_index(idx_ack)
            print(f" [RX] Aguardando ACK | hop={idx_ack} | {canais[idx_ack]/1e6:.3f} MHz ...")
        else:
            print(f" [RX] Aguardando ACK na frequência fixa ...")

        t_rx_start = time.time()
        h, p = lora.receive_packet(timeout_ms=ack_timeout_ms)
        m.rx_time_pure += (time.time() - t_rx_start)

        if h and h is not lora.RX_CRC_ERROR and h.flag == lora.FLAG_BVACK:
            m.rssi_samples.append(lora.get_pkt_rssi())
            try:
                m.snr_samples.append(lora.get_pkt_snr())
            except AttributeError:
                pass 
                
            bitmap       = int.from_bytes(p[:8], 'little')
            seq_base_ack = h.seq_num
            confirmados  = 0
            for i in range(h.batch_size):
                if (bitmap >> i) & 1:
                    id_conf = seq_base_ack + i
                    if id_conf in fila_pendente:
                        fila_pendente.remove(id_conf)
                        confirmados += 1

            print(f" [ACK-OK] {confirmados} confirmados. Pendentes: {len(fila_pendente)}")
            if confirmados > 0:
                janela_atual += 1
                time.sleep(0.1)
        else:
            print(f" [TIMEOUT] Sem ACK. Retransmitindo na PRÓXIMA âncora de canais.")
            m.timeouts        += 1
            m.retransmissions += W

        if modo_fhss:
            idx_start_window = (idx_start_window + W) % len(canais)

    m.tx_end_imagem = time.time()

    # -----------------------------------------------------------------------
    # Teardown 4-Way
    # -----------------------------------------------------------------------
    print("\n--- Finalizando Conexão (Teardown 4-Way) ---")
    
    fin_ack_recebido = False
    
    if modo_fhss:
        hop_fin = idx_start_window % len(canais)
        lora.set_fhss_base_index(hop_fin)
        print(f" [TEARDOWN] Canal de encerramento: hop={hop_fin} ({canais[hop_fin]/1e6:.3f} MHz)")

    for _ in range(4):
        print("[TEARDOWN 1/4] Enviando FIN para o Gateway...")
        lora.send_packet(lora.criar_header(GATEWAY_EUI, NODE_EUI, lora.FLAG_FIN, 0, 0))
        t = time.time()
        while time.time() - t < 4.0:
            t_rx_fin_start = time.time()
            h, _ = lora.receive_packet(timeout_ms=1000)
            m.rx_time_pure += (time.time() - t_rx_fin_start)
            
            if h and h is not lora.RX_CRC_ERROR:
                if h.flag == lora.FLAG_ACK:
                    print("[TEARDOWN 2/4] FIN-ACK recebido do Gateway!")
                elif h.flag == lora.FLAG_FIN:
                    print("[TEARDOWN 3/4] FIN recebido do Gateway! Respondendo com ACK...")
                    lora.send_packet(lora.criar_header(GATEWAY_EUI, NODE_EUI, lora.FLAG_ACK, 0, 0))
                    print("[TEARDOWN 4/4] ACK final enviado com sucesso.")
                    fin_ack_recebido = True
                    break
        if fin_ack_recebido:
            break
        time.sleep(0.5)

    m.end_time = time.time()
    gerar_relatorio_cientifico(m, modo_str, num_canais, canais)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[!] Node encerrado pelo usuário via Ctrl+C. Transmissão interrompida.")
        sys.exit(0)
