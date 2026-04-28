// lora_driver.c
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <math.h>
#include <wiringPi.h>
#include <wiringPiSPI.h>

#define REG_FIFO                    0x00
#define REG_OPMODE                  0x01
#define REG_FRF_MSB                 0x06
#define REG_FRF_MID                 0x07
#define REG_FRF_LSB                 0x08
#define REG_PA_CONFIG               0x09
#define REG_FIFO_ADDR_PTR           0x0D
#define REG_FIFO_TX_BASE_AD         0x0E
#define REG_FIFO_RX_BASE_AD         0x0F
#define REG_FIFO_RX_CURRENT_ADDR    0x10
#define REG_IRQ_FLAGS               0x12
#define REG_RX_NB_BYTES             0x13
#define REG_PKT_SNR_VALUE           0x19
#define REG_PKT_RSSI_VALUE          0x1A
#define REG_RX_PACKET_CNT_VALUE_MSB 0x16
#define REG_RX_PACKET_CNT_VALUE_LSB 0x17
#define REG_MODEM_CONFIG1           0x1D
#define REG_MODEM_CONFIG2           0x1E
#define REG_MODEM_CONFIG3           0x26
#define REG_PAYLOAD_LENGTH          0x22
#define REG_MAX_PAYLOAD_LENGTH      0x23
#define REG_HOP_PERIOD              0x24
#define REG_PREAMBLE_MSB            0x20
#define REG_PREAMBLE_LSB            0x21
#define REG_SYNC_WORD               0x39
#define REG_DIO_MAPPING_1           0x40
#define REG_VERSION                 0x42
#define REG_PA_DAC                  0x5A

#define OPMODE_SLEEP     0x00
#define OPMODE_STANDBY   0x01
#define OPMODE_TX        0x03
#define OPMODE_RX        0x05

#define IRQ_TX_DONE_MASK        0x08
#define IRQ_RX_DONE_MASK        0x40
#define IRQ_CRC_ERR_MASK        0x20


#define SSPIN   6   
#define RST     0   


#define CHANNEL 0
#define SPI_SPEED_HZ  8000000
#define PREAMBLE_LEN  16

const uint8_t BW_MAP[] = {0x70, 0x80, 0x90};
const uint8_t CR_MAP[] = {0x02, 0x04, 0x06, 0x08};
bool sx1272 = false;

uint32_t fhss_channels[256];
int num_fhss_channels = 0;
int current_hop_idx   = 0;
int current_base_idx  = 0;
int hop_period_sym    = 0;

uint32_t metrics_tx[256] = {0};
uint32_t metrics_rx[256] = {0};

void selectreceiver()   { digitalWrite(SSPIN, LOW);  }
void unselectreceiver() { digitalWrite(SSPIN, HIGH); }

uint8_t readReg(uint8_t addr) {
    unsigned char spibuf[2];
    selectreceiver();
    spibuf[0] = addr & 0x7F; spibuf[1] = 0x00;
    wiringPiSPIDataRW(CHANNEL, spibuf, 2);
    unselectreceiver();
    return spibuf[1];
}

void writeReg(uint8_t addr, uint8_t value) {
    unsigned char spibuf[2];
    spibuf[0] = addr | 0x80; spibuf[1] = value;
    selectreceiver();
    wiringPiSPIDataRW(CHANNEL, spibuf, 2);
    unselectreceiver();
}

void SetFrequencyRaw(uint32_t freq) {
    uint64_t frf = ((uint64_t)freq << 19) / 32000000;
    unsigned char spibuf[4];
    spibuf[0] = REG_FRF_MSB | 0x80;
    spibuf[1] = (uint8_t)(frf >> 16);
    spibuf[2] = (uint8_t)(frf >>  8);
    spibuf[3] = (uint8_t)(frf >>  0);
    selectreceiver();
    wiringPiSPIDataRW(CHANNEL, spibuf, 4);
    unselectreceiver();
}

void opmode(uint8_t mode) {
    writeReg(REG_OPMODE, (readReg(REG_OPMODE) & ~0x07) | mode);
}

void SetFhssTable(uint32_t *channels, int num) {
    if (num > 256) num = 256;
    for (int i = 0; i < num; i++) fhss_channels[i] = channels[i];
    num_fhss_channels = num;
}

void SetFhssPeriod(uint8_t period_symbols) {
    hop_period_sym = period_symbols;
}

void SetFhssBaseIndex(int idx) {
    if (num_fhss_channels > 0) current_base_idx = idx % num_fhss_channels;
    else current_base_idx = 0;
    current_hop_idx = current_base_idx;
}

void GetMetrics(uint32_t *tx_out, uint32_t *rx_out) {
    for (int i = 0; i < 256; i++) {
        tx_out[i] = metrics_tx[i];
        rx_out[i] = metrics_rx[i];
    }
}

void SetFrequency(uint32_t freq) {
    opmode(OPMODE_STANDBY);
    SetFrequencyRaw(freq);
}

void SetModemConfig(int sf, int bw_idx, int cr_idx) {
    opmode(OPMODE_STANDBY);

    if (sf < 6) sf = 6; if (sf > 12) sf = 12;
    if (bw_idx < 0) bw_idx = 0; if (bw_idx > 2) bw_idx = 2;
    if (cr_idx < 1) cr_idx = 1; if (cr_idx > 4) cr_idx = 4;

    uint8_t config1 = BW_MAP[bw_idx] | CR_MAP[cr_idx - 1];
    uint8_t config2 = (sf << 4) | 0x07; 

    double bw_val = (bw_idx == 0) ? 125000.0 : (bw_idx == 1 ? 250000.0 : 500000.0);
    double t_sym  = (pow(2, sf) / bw_val) * 1000.0;

    uint8_t config3 = 0x04;
    if (t_sym > 16.0) config3 |= 0x08;

    writeReg(REG_PREAMBLE_MSB, (PREAMBLE_LEN >> 8) & 0xFF);
    writeReg(REG_PREAMBLE_LSB,  PREAMBLE_LEN & 0xFF);

    if (sx1272) {
        writeReg(REG_MODEM_CONFIG1, config1);
        writeReg(REG_MODEM_CONFIG2, config2);
    } else {
        writeReg(REG_MODEM_CONFIG1, config1);
        writeReg(REG_MODEM_CONFIG2, config2);
        writeReg(REG_MODEM_CONFIG3, config3);
    }
}

void InitLoRa(int sf, int bw_idx, int cr_idx, uint32_t freq) {
    wiringPiSetup();
    
    pinMode(SSPIN, OUTPUT); 
    pinMode(RST, OUTPUT);
    

    wiringPiSPISetup(CHANNEL, SPI_SPEED_HZ);

    digitalWrite(RST, HIGH); delay(100);
    digitalWrite(RST, LOW);  delay(100);
    digitalWrite(RST, HIGH); delay(100);

    uint8_t version = readReg(REG_VERSION);
    sx1272 = (version == 0x22);

    opmode(OPMODE_SLEEP);
    writeReg(REG_OPMODE, 0x80);
    opmode(OPMODE_STANDBY);

    SetFrequency(freq);
    SetModemConfig(sf, bw_idx, cr_idx);

    writeReg(REG_SYNC_WORD, 0x34);
    writeReg(REG_MAX_PAYLOAD_LENGTH, 0xFF);
    writeReg(REG_FIFO_ADDR_PTR, readReg(REG_FIFO_RX_BASE_AD));

    writeReg(REG_PA_CONFIG, 0x8F);
    writeReg(REG_PA_DAC, 0x84);
}

void SendPacketC(uint8_t *buf, int size) {
    opmode(OPMODE_STANDBY);
    writeReg(REG_DIO_MAPPING_1, 0x50); 
    writeReg(REG_IRQ_FLAGS, 0xFF);
    writeReg(REG_FIFO_TX_BASE_AD, 0x00);
    writeReg(REG_FIFO_ADDR_PTR, 0x00);
    writeReg(REG_PAYLOAD_LENGTH, size);

    unsigned char spibuf[256];
    spibuf[0] = REG_FIFO | 0x80;
    for (int i = 0; i < size; i++) spibuf[i + 1] = buf[i];
    selectreceiver();
    wiringPiSPIDataRW(CHANNEL, spibuf, size + 1);
    unselectreceiver();

    if (num_fhss_channels > 0) {
        writeReg(REG_HOP_PERIOD, hop_period_sym);
        SetFrequencyRaw(fhss_channels[current_hop_idx]);
    }

    opmode(OPMODE_TX);

    unsigned long start = millis();
    
    // Polling SPI: Espera a flag de TxDone subir (bit 3)
    while ((readReg(REG_IRQ_FLAGS) & IRQ_TX_DONE_MASK) == 0) {
        if (millis() - start > 10000) break; // Timeout de segurança
        delay(1); // Libera o uso da CPU enquanto espera
    }
    
    writeReg(REG_IRQ_FLAGS, 0xFF); // Limpa as flags

    if (num_fhss_channels > 0) {
        metrics_tx[current_hop_idx]++;
        current_hop_idx = (current_hop_idx + 1) % num_fhss_channels;
    }
}

int ReceivePacketC(uint8_t *buf, int timeout_ms) {

    if ((readReg(REG_OPMODE) & 0x07) != OPMODE_RX) {
        opmode(OPMODE_STANDBY);
        writeReg(REG_DIO_MAPPING_1, 0x10);
        writeReg(REG_FIFO_ADDR_PTR, readReg(REG_FIFO_RX_BASE_AD));
        writeReg(REG_IRQ_FLAGS, 0xFF);
        writeReg(REG_HOP_PERIOD, hop_period_sym);

        if (num_fhss_channels > 0) {
            SetFrequencyRaw(fhss_channels[current_hop_idx]);
        }
        opmode(OPMODE_RX);
    }

    unsigned long start = millis();
    
    // Polling SPI: Espera por RxDone (bit 6) ou CrcError (bit 5)
    while ((readReg(REG_IRQ_FLAGS) & (IRQ_RX_DONE_MASK | IRQ_CRC_ERR_MASK)) == 0) {
        if (timeout_ms > 0 && (millis() - start > timeout_ms)) {
            return 0; // Timeout expirou antes de receber
        }
        delay(1); // Libera o uso da CPU enquanto espera
    }

    uint8_t irq = readReg(REG_IRQ_FLAGS);

    if (irq & IRQ_CRC_ERR_MASK) {
        opmode(OPMODE_STANDBY);
        writeReg(REG_IRQ_FLAGS, 0xFF);
        writeReg(REG_FIFO_ADDR_PTR, readReg(REG_FIFO_RX_BASE_AD));

        if (num_fhss_channels > 0) {
            metrics_rx[current_hop_idx]++;
            current_hop_idx = (current_hop_idx + 1) % num_fhss_channels;
            printf("  [RX-ERRO] Falha de CRC. Próxima escuta no Canal %d\n", current_hop_idx);
        }
        return -2;
    }

    if (irq & IRQ_RX_DONE_MASK) {
        uint8_t len = readReg(REG_RX_NB_BYTES);
        uint8_t currentAddr = readReg(REG_FIFO_RX_CURRENT_ADDR);
        writeReg(REG_FIFO_ADDR_PTR, currentAddr);

        unsigned char spibuf[257];
        spibuf[0] = REG_FIFO & 0x7F;
        for (int i = 1; i <= len; i++) spibuf[i] = 0x00;
        selectreceiver();
        wiringPiSPIDataRW(CHANNEL, spibuf, len + 1);
        unselectreceiver();
        for (int i = 0; i < len; i++) buf[i] = spibuf[i + 1];

        writeReg(REG_IRQ_FLAGS, 0xFF);
        opmode(OPMODE_STANDBY);

        if (num_fhss_channels > 0) {
            metrics_rx[current_hop_idx]++;
            current_hop_idx = (current_hop_idx + 1) % num_fhss_channels;
        }
        
        return len;
    }

    return 0;
}

float GetPktSnr() {
    int8_t rawSnr = (int8_t)readReg(REG_PKT_SNR_VALUE);
    return rawSnr * 0.25;
}

int GetPktRssi() {
    return (int)readReg(REG_PKT_RSSI_VALUE) - 157;
}

int GetValidPacketCount() {
    return (readReg(REG_RX_PACKET_CNT_VALUE_MSB) << 8) | readReg(REG_RX_PACKET_CNT_VALUE_LSB);
}

void SetRxMode() {
    writeReg(REG_DIO_MAPPING_1, 0x10); 
    writeReg(REG_IRQ_FLAGS, 0xFF);
    opmode(OPMODE_RX);
}

// Atualizado para checar o status direto do registrador SPI (caso o Python precise)
int CheckDio0() { 
    return (readReg(REG_IRQ_FLAGS) & IRQ_RX_DONE_MASK) ? 1 : 0; 
}

void ClearIrqFlags() {
    writeReg(REG_IRQ_FLAGS, 0xFF);
}


// Coloca o chip no menor consumo possível (uA)
void SetSleepMode() {
    opmode(OPMODE_SLEEP);
}

// Acorda o chip e deixa o oscilador pronto para ação
void SetStandbyMode() {
    opmode(OPMODE_STANDBY);
}
