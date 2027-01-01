#include <fcntl.h>
#include <mach/mach_time.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include "annibale_sensors.h"

int main(void) {
    int fd = open(ANNIBALE_SENSORS_DEVICE, O_RDONLY);
    if (fd < 0) { perror("sensors"); return 1; }
    mach_timebase_info_data_t tb;
    mach_timebase_info(&tb);
    unsigned long cmd[] = {ANNIBALE_SENSORS_GET_MAG_V2, ANNIBALE_SENSORS_GET_GYRO_V2};
    uint32_t first[2] = {}, last[2] = {}, seen[2] = {};
    uint64_t timestamp[2] = {}, gap[2] = {};
    uint64_t end = mach_absolute_time() + 6000000000ull * tb.denom / tb.numer;
    do {
        for (int i = 0; i < 2; i++) {
            struct annibale_motion_snapshot_v2 s;
            if (ioctl(fd, cmd[i], &s)) { perror("snapshot"); return 2; }
            if (s.sample.sequence == last[i]) continue;
            uint64_t dt = s.sample.received_at - timestamp[i];
            if (!seen[i]) first[i] = s.sample.sequence;
            else if (dt > gap[i]) gap[i] = dt;
            timestamp[i] = s.sample.received_at;
            last[i] = s.sample.sequence;
            seen[i]++;
        }
        usleep(5000);
    } while (mach_absolute_time() < end);
    for (int i = 0; i < 2; i++)
        printf("%s samples=%u snapshots=%u max_ms=%llu\n", i ? "gyro" : "mag",
               last[i] - first[i] + 1, seen[i], gap[i] * tb.numer / tb.denom / 1000000);
}
