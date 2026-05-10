#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <unistd.h>
#include <fcntl.h>
#include <string.h>
#include <math.h>
#include <linux/spi/spidev.h>
#include <sys/ioctl.h>
#include <signal.h>
#include <time.h>

// ── SPI / MCP3008 ─────────────────────────────────────────────────────────────
#define SPI_DEVICE          "/dev/spidev0.0"
#define SPI_SPEED           3600000
#define SPI_BITS            8
#define NUM_CHANNELS        4

// ── Recording ─────────────────────────────────────────────────────────────────
#define TARGET_RATE         48000
#define RECORD_SECONDS      12
#define TOTAL_SAMPLES       (TARGET_RATE * RECORD_SECONDS)  // 576000

// ── DSP ───────────────────────────────────────────────────────────────────────
#define HP_ALPHA            0.995f
#define GAIN                50.0f
#define LP_ALPHA            0.3f
#define NOISE_GATE          8.0f

// ── Globals ───────────────────────────────────────────────────────────────────
static volatile int running = 1;
static int spi_fd = -1;

void handle_sigint(int sig) { (void)sig; running = 0; }

// ── WAV header ────────────────────────────────────────────────────────────────
typedef struct {
    char     riff[4];
    uint32_t file_size;
    char     wave[4];
    char     fmt_id[4];
    uint32_t fmt_size;
    uint16_t format;
    uint16_t channels;
    uint32_t sample_rate;
    uint32_t byte_rate;
    uint16_t block_align;
    uint16_t bits_per_sample;
    char     data_id[4];
    uint32_t data_size;
} __attribute__((packed)) wav_header_t;

static void wav_write_header(FILE *f, uint32_t sample_rate, uint32_t num_samples) {
    uint32_t data_size = num_samples * 2;  // 16-bit = 2 bytes per sample
    wav_header_t hdr = {
        .riff            = {'R','I','F','F'},
        .file_size       = data_size + 36,
        .wave            = {'W','A','V','E'},
        .fmt_id          = {'f','m','t',' '},
        .fmt_size        = 16,
        .format          = 1,
        .channels        = 1,
        .sample_rate     = sample_rate,
        .byte_rate       = sample_rate * 2,
        .block_align     = 2,
        .bits_per_sample = 16,
        .data_id         = {'d','a','t','a'},
        .data_size       = data_size
    };
    fwrite(&hdr, sizeof(hdr), 1, f);
}

// ── SPI ───────────────────────────────────────────────────────────────────────
static int spi_init(const char *device) {
    int fd = open(device, O_RDWR);
    if (fd < 0) { perror("open SPI"); return -1; }
    uint8_t  mode  = SPI_MODE_0;
    uint32_t speed = SPI_SPEED;
    uint8_t  bits  = SPI_BITS;
    if (ioctl(fd, SPI_IOC_WR_MODE,          &mode)  < 0 ||
        ioctl(fd, SPI_IOC_WR_MAX_SPEED_HZ,  &speed) < 0 ||
        ioctl(fd, SPI_IOC_WR_BITS_PER_WORD, &bits)  < 0) {
        perror("SPI ioctl"); close(fd); return -1;
    }
    return fd;
}

static inline int mcp3008_read(int fd, int channel) {
    uint8_t tx[3] = { 0x01, (0x08 | channel) << 4, 0x00 };
    uint8_t rx[3] = { 0 };
    struct spi_ioc_transfer t = {
        .tx_buf        = (unsigned long)tx,
        .rx_buf        = (unsigned long)rx,
        .len           = 3,
        .speed_hz      = SPI_SPEED,
        .bits_per_word = SPI_BITS,
        .delay_usecs   = 0,
    };
    if (ioctl(fd, SPI_IOC_MESSAGE(1), &t) < 0) return 512;
    return ((rx[1] & 0x03) << 8) | rx[2];
}

int main(int argc, char *argv[]) {
    signal(SIGINT, handle_sigint);

    // Default output directory, can be overridden by command line arg
    const char *out_dir = "/home/banana/BirdSongs/Recordings";
    if (argc > 1) out_dir = argv[1];

    // Create output directory
    char cmd[512];
    snprintf(cmd, sizeof(cmd), "mkdir -p %s", out_dir);
    system(cmd);

    // Open SPI
    spi_fd = spi_init(SPI_DEVICE);
    if (spi_fd < 0) return EXIT_FAILURE;

    // ── Measure SPI sample rate ──────────────────────────────────────────
    printf("Measuring SPI sample rate (%d channels)...\n", NUM_CHANNELS);
    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    int measure_count = 0;
    do {
        for (int ch = 0; ch < NUM_CHANNELS; ch++)
            mcp3008_read(spi_fd, ch);
        measure_count++;
        clock_gettime(CLOCK_MONOTONIC, &t1);
    } while ((t1.tv_sec - t0.tv_sec) < 1);
    double elapsed = (t1.tv_sec - t0.tv_sec) + (t1.tv_nsec - t0.tv_nsec) / 1e9;
    double groups_per_sec = measure_count / elapsed;
    printf("Sample groups per second: %.1f (%.1f Hz per channel)\n",
           groups_per_sec, groups_per_sec);

    double resample_ratio = groups_per_sec / TARGET_RATE;
    printf("Resample ratio: %.4f\n", resample_ratio);

    // ── Allocate output buffers ──────────────────────────────────────────
    int16_t **out_buf = malloc(NUM_CHANNELS * sizeof(int16_t *));
    for (int ch = 0; ch < NUM_CHANNELS; ch++)
        out_buf[ch] = calloc(TOTAL_SAMPLES + 1024, sizeof(int16_t));  // extra margin

    // ── DSP state ────────────────────────────────────────────────────────
    float hp_x[NUM_CHANNELS], hp_y[NUM_CHANNELS];
    float lp_y[NUM_CHANNELS], prev[NUM_CHANNELS];
    memset(hp_x, 0, sizeof(hp_x));
    memset(hp_y, 0, sizeof(hp_y));
    memset(lp_y, 0, sizeof(lp_y));
    memset(prev, 0, sizeof(prev));

    // ── Record ───────────────────────────────────────────────────────────
    int out_idx = 0;
    double phase = 0.0;

    printf("Recording %d seconds from %d channels...\n", RECORD_SECONDS, NUM_CHANNELS);
    clock_gettime(CLOCK_MONOTONIC, &t0);

    while (running && out_idx < TOTAL_SAMPLES) {
        float filtered[NUM_CHANNELS];

        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            int raw = mcp3008_read(spi_fd, ch);
            float curr = (float)(raw - 512);

            // High-pass (DC block)
            float hpy = HP_ALPHA * (hp_y[ch] + curr - hp_x[ch]);
            hp_x[ch] = curr;
            hp_y[ch] = hpy;

            // Low-pass filter
            lp_y[ch] = lp_y[ch] + LP_ALPHA * (hpy - lp_y[ch]);

            // Noise gate
            float out = lp_y[ch];
            if (out > -NOISE_GATE && out < NOISE_GATE) out = 0.0f;
            filtered[ch] = out;
        }

        // Resample
        phase += 1.0;
        while (phase >= resample_ratio && out_idx < TOTAL_SAMPLES) {
            phase -= resample_ratio;
            float frac = (float)(phase / resample_ratio);

            for (int ch = 0; ch < NUM_CHANNELS; ch++) {
                float interp = prev[ch] + frac * (filtered[ch] - prev[ch]);
                float g = interp * GAIN;
                if (g >  32767.0f) g =  32767.0f;
                if (g < -32768.0f) g = -32768.0f;
                out_buf[ch][out_idx] = (int16_t)g;
            }
            out_idx++;
        }

        for (int ch = 0; ch < NUM_CHANNELS; ch++)
            prev[ch] = filtered[ch];
    }

    clock_gettime(CLOCK_MONOTONIC, &t1);
    double rec_elapsed = (t1.tv_sec - t0.tv_sec) + (t1.tv_nsec - t0.tv_nsec) / 1e9;
    printf("Recorded %d samples in %.2f seconds\n", out_idx, rec_elapsed);

    // ── Generate timestamp for filenames ─────────────────────────────────
    time_t now = time(NULL);
    struct tm *tm_info = localtime(&now);
    char timestamp[64];
    strftime(timestamp, sizeof(timestamp), "%Y-%m-%d_%H%M%S", tm_info);

    // ── Write WAV files ──────────────────────────────────────────────────
    for (int ch = 0; ch < NUM_CHANNELS; ch++) {
        char path[512];
        snprintf(path, sizeof(path), "%s/%s_ch%d.wav", out_dir, timestamp, ch);

        FILE *f = fopen(path, "wb");
        if (!f) {
            fprintf(stderr, "Failed to open %s\n", path);
            continue;
        }
        wav_write_header(f, TARGET_RATE, out_idx);
        fwrite(out_buf[ch], sizeof(int16_t), out_idx, f);
        fclose(f);
        printf("Saved: %s\n", path);
    }

    // ── Write metadata file (for the API) ────────────────────────────────
    char meta_path[512];
    snprintf(meta_path, sizeof(meta_path), "%s/%s_meta.json", out_dir, timestamp);
    FILE *mf = fopen(meta_path, "w");
    if (mf) {
        fprintf(mf, "{\n");
        fprintf(mf, "  \"timestamp\": \"%s\",\n", timestamp);
        fprintf(mf, "  \"channels\": %d,\n", NUM_CHANNELS);
        fprintf(mf, "  \"sample_rate\": %d,\n", TARGET_RATE);
        fprintf(mf, "  \"duration_seconds\": %d,\n", RECORD_SECONDS);
        fprintf(mf, "  \"actual_samples\": %d,\n", out_idx);
        fprintf(mf, "  \"spi_rate\": %.1f,\n", groups_per_sec);
        fprintf(mf, "  \"files\": [\n");
        for (int ch = 0; ch < NUM_CHANNELS; ch++) {
            fprintf(mf, "    \"%s_ch%d.wav\"%s\n", timestamp, ch,
                    ch < NUM_CHANNELS - 1 ? "," : "");
        }
        fprintf(mf, "  ]\n");
        fprintf(mf, "}\n");
        fclose(mf);
        printf("Metadata: %s\n", meta_path);
    }

    // ── Cleanup ──────────────────────────────────────────────────────────
    for (int ch = 0; ch < NUM_CHANNELS; ch++)
        free(out_buf[ch]);
    free(out_buf);
    close(spi_fd);

    printf("Done.\n");
    return EXIT_SUCCESS;
}
