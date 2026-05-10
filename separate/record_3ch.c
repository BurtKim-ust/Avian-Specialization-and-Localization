/*
 * record_3ch.c
 *
 * Records from 3 microphones on MCP3008 channels 0-2 via SPI0.
 * Saves:
 *   - 3 separate mono WAV files: mic0.wav, mic1.wav, mic2.wav (for BirdNET)
 *   - 1 interleaved 3-channel WAV: mics.wav (for DOA localization)
 *
 * Build:
 *   gcc -O2 -o record_3ch record_3ch.c -lm
 *
 * Run:
 *   sudo ./record_3ch              (records for DURATION_SEC seconds)
 *   sudo ./record_3ch 10           (records for 10 seconds)
 *
 * Prerequisites:
 *   - SPI enabled: sudo raspi-config -> Interface Options -> SPI -> Enable
 *   - /dev/spidev0.0 must exist
 */

#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>
#include <sys/ioctl.h>
#include <linux/spi/spidev.h>

/* ── Configuration ──────────────────────────────────────────────── */
#define SPI_DEVICE      "/dev/spidev0.0"
#define SPI_CLOCK_HZ    3600000   /* 3.6 MHz SPI clock */
#define SAMPLE_RATE     20000     /* Hz target — actual rate written to WAV header */
#define DURATION_SEC    12        /* seconds */
#define NUM_CHANNELS    3         /* MCP3008 channels 0, 1, 2 */
#define BITS_PER_SAMPLE 16

/* Output filenames — individual mono files for BirdNET */
static const char *OUTPUT_FILES[NUM_CHANNELS] = {
    "./new_recs/mic0.wav", "./new_recs/mic1.wav", "./new_recs/mic2.wav"
};

/* Interleaved 3-channel output for DOA */
#define INTERLEAVED_FILE "./new_recs/mics.wav"

/* MCP3008 channels to sample (change if your wiring differs) */
static const uint8_t MIC_CHANNELS[NUM_CHANNELS] = {0, 1, 2};

#define TOTAL_SAMPLES   ((uint32_t)SAMPLE_RATE * DURATION_SEC)

/* ── WAV header ─────────────────────────────────────────────────── */
typedef struct {
    char     riff[4];
    uint32_t chunk_size;
    char     wave[4];
    char     fmt[4];
    uint32_t subchunk1_size;
    uint16_t audio_format;
    uint16_t num_channels;
    uint32_t sample_rate;
    uint32_t byte_rate;
    uint16_t block_align;
    uint16_t bits_per_sample;
    char     data[4];
    uint32_t subchunk2_size;
} __attribute__((packed)) WavHeader;

static void fill_wav_header(WavHeader *h, uint16_t num_ch,
                            uint32_t num_samples, uint32_t sample_rate)
{
    uint16_t block_align = num_ch * (BITS_PER_SAMPLE / 8);
    memcpy(h->riff, "RIFF", 4);
    h->chunk_size      = 36 + num_samples * block_align;
    memcpy(h->wave, "WAVE", 4);
    memcpy(h->fmt,  "fmt ", 4);
    h->subchunk1_size  = 16;
    h->audio_format    = 1;          /* PCM */
    h->num_channels    = num_ch;
    h->sample_rate     = sample_rate;
    h->byte_rate       = sample_rate * block_align;
    h->block_align     = block_align;
    h->bits_per_sample = BITS_PER_SAMPLE;
    memcpy(h->data, "data", 4);
    h->subchunk2_size  = num_samples * block_align;
}

/* ── Read all NUM_CHANNELS in one batched ioctl call ────────────── */
static void read_all_channels(int fd, uint16_t out[NUM_CHANNELS])
{
    uint8_t tx[NUM_CHANNELS][3];
    uint8_t rx[NUM_CHANNELS][3];
    struct spi_ioc_transfer tr[NUM_CHANNELS];

    for (int c = 0; c < NUM_CHANNELS; c++) {
        tx[c][0] = 0x01;
        tx[c][1] = (uint8_t)(0x80 | (MIC_CHANNELS[c] << 4));
        tx[c][2] = 0x00;
        memset(rx[c], 0, 3);

        memset(&tr[c], 0, sizeof(tr[c]));
        tr[c].tx_buf        = (unsigned long)tx[c];
        tr[c].rx_buf        = (unsigned long)rx[c];
        tr[c].len           = 3;
        tr[c].speed_hz      = SPI_CLOCK_HZ;
        tr[c].bits_per_word = 8;
        tr[c].delay_usecs   = 2;
        tr[c].cs_change     = 1;
    }
    tr[NUM_CHANNELS - 1].cs_change = 0;

    if (ioctl(fd, SPI_IOC_MESSAGE(NUM_CHANNELS), tr) < 0) {
        perror("SPI_IOC_MESSAGE failed");
        for (int c = 0; c < NUM_CHANNELS; c++) out[c] = 512;
        return;
    }

    for (int c = 0; c < NUM_CHANNELS; c++)
        out[c] = (uint16_t)(((rx[c][1] & 0x03) << 8) | rx[c][2]);
}

/* ── Main ───────────────────────────────────────────────────────── */
int main(int argc, char *argv[])
{
    int duration_sec = DURATION_SEC;
    if (argc >= 2) {
        duration_sec = atoi(argv[1]);
        if (duration_sec <= 0) {
            fprintf(stderr, "Usage: %s [duration_seconds]\n", argv[0]);
            return 1;
        }
    }
    uint32_t total_samples = (uint32_t)SAMPLE_RATE * duration_sec;

    /* Open & configure SPI */
    int fd = open(SPI_DEVICE, O_RDWR);
    if (fd < 0) {
        perror("Cannot open " SPI_DEVICE);
        fprintf(stderr, "Run with sudo and check SPI is enabled (raspi-config).\n");
        return 1;
    }
    uint8_t  mode  = SPI_MODE_0;
    uint8_t  bits  = 8;
    uint32_t speed = SPI_CLOCK_HZ;
    ioctl(fd, SPI_IOC_WR_MODE,          &mode);
    ioctl(fd, SPI_IOC_WR_BITS_PER_WORD, &bits);
    ioctl(fd, SPI_IOC_WR_MAX_SPEED_HZ,  &speed);

    uint32_t speed_r = 0;
    ioctl(fd, SPI_IOC_RD_MAX_SPEED_HZ, &speed_r);
    printf("SPI open: mode=0, speed=%u Hz\n", speed_r);

    /* Separate buffer per channel */
    int16_t *buf[NUM_CHANNELS];
    for (int c = 0; c < NUM_CHANNELS; c++) {
        buf[c] = calloc(total_samples, sizeof(int16_t));
        if (!buf[c]) { fprintf(stderr, "Out of memory\n"); return 1; }
    }

    /* Interleaved buffer for mics.wav */
    int16_t *interleaved = calloc(total_samples * NUM_CHANNELS, sizeof(int16_t));
    if (!interleaved) { fprintf(stderr, "Out of memory (interleaved)\n"); return 1; }

    /* ── Sampling loop ──────────────────────────────────────────── */
    printf("Recording %d channels for %d s\n", NUM_CHANNELS, duration_sec);
    printf("  Mono files: mic0.wav, mic1.wav, mic2.wav\n");
    printf("  Interleaved: mics.wav\n");
    fflush(stdout);

    struct timespec t_start, t_now, t_end;
    clock_gettime(CLOCK_MONOTONIC, &t_start);

    uint32_t captured = 0;
    uint32_t last_progress = 0;

    while (captured < total_samples) {
        uint16_t raw[NUM_CHANNELS];
        read_all_channels(fd, raw);

        for (int c = 0; c < NUM_CHANNELS; c++) {
            int16_t sample = (int16_t)((raw[c] - 512) * 64);
            buf[c][captured] = sample;
            interleaved[captured * NUM_CHANNELS + c] = sample;
        }

        captured++;

        /* Check wall clock every 256 samples to keep overhead low */
        if ((captured & 0xFF) == 0) {
            clock_gettime(CLOCK_MONOTONIC, &t_now);
            double elapsed_now = (t_now.tv_sec  - t_start.tv_sec) +
                                 (t_now.tv_nsec - t_start.tv_nsec) * 1e-9;

            uint32_t sec_done = (uint32_t)elapsed_now;
            if (sec_done > last_progress) {
                last_progress = sec_done;
                printf("  %u / %d s  (%u samples captured)\n",
                       sec_done, duration_sec, captured);
                fflush(stdout);
            }

            if (elapsed_now >= (double)duration_sec)
                break;
        }
    }

    clock_gettime(CLOCK_MONOTONIC, &t_end);
    double elapsed = (t_end.tv_sec  - t_start.tv_sec) +
                     (t_end.tv_nsec - t_start.tv_nsec) * 1e-9;
    uint32_t achieved_rate = (uint32_t)(captured / elapsed + 0.5);

    printf("Capture done in %.3f s (target %d s).\n", elapsed, duration_sec);
    printf("Achieved sample rate: %u Hz (target %d Hz)\n", achieved_rate, SAMPLE_RATE);
    if (achieved_rate < (uint32_t)(SAMPLE_RATE * 0.95))
        printf("NOTE: rate >5%% below target -- WAV written at measured rate "
               "so playback speed is correct.\n");

    close(fd);

    /* ── Write individual mono WAV files ────────────────────────── */
    for (int c = 0; c < NUM_CHANNELS; c++) {
        FILE *fp = fopen(OUTPUT_FILES[c], "wb");
        if (!fp) { perror(OUTPUT_FILES[c]); return 1; }

        WavHeader hdr;
        fill_wav_header(&hdr, 1, captured, achieved_rate);
        fwrite(&hdr, sizeof(hdr), 1, fp);
        fwrite(buf[c], sizeof(int16_t), captured, fp);
        fclose(fp);
        free(buf[c]);

        printf("Saved %s  (%u samples, mono, 16-bit PCM, %u Hz,  %.2f MB)\n",
               OUTPUT_FILES[c], captured, achieved_rate,
               (double)(sizeof(WavHeader) + captured * 2) / 1048576.0);
    }

    /* ── Write interleaved 3-channel WAV ────────────────────────── */
    {
        FILE *fp = fopen(INTERLEAVED_FILE, "wb");
        if (!fp) { perror(INTERLEAVED_FILE); free(interleaved); return 1; }

        WavHeader hdr;
        fill_wav_header(&hdr, NUM_CHANNELS, captured, achieved_rate);
        fwrite(&hdr, sizeof(hdr), 1, fp);
        fwrite(interleaved, sizeof(int16_t), captured * NUM_CHANNELS, fp);
        fclose(fp);

        double mb = (double)(sizeof(WavHeader) + captured * NUM_CHANNELS * 2) / 1048576.0;
        printf("Saved %s  (%u frames, %d-ch interleaved, 16-bit PCM, %u Hz,  %.2f MB)\n",
               INTERLEAVED_FILE, captured, NUM_CHANNELS, achieved_rate, mb);
    }
    free(interleaved);

    printf("Done.\n");
    return 0;
}
