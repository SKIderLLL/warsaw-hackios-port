#ifdef WARSAW_PANEL
#import <ARKit/ARKit.h>
#import <objc/runtime.h>
#import <OSLog/OSLog.h>
#import <CoreMotion/CoreMotion.h>
#include <fcntl.h>
#include <unistd.h>
#include <stdio.h>

static void (*run)(ARSession *, SEL, ARConfiguration *, ARSessionRunOptions);
static __weak ARSession *session;

static void observe(ARSession *s, SEL cmd, ARConfiguration *config, ARSessionRunOptions options)
{
    run(s, cmd, config, options);
    session = s;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        NSDate *start = NSDate.date;
        CMMotionManager *motion = [CMMotionManager new];
        motion.deviceMotionUpdateInterval = 0.01;
        __block double first = 0, last = 0, gap = 0, arrival = 0, pause = 0;
        __block unsigned count = 0, late = 0;
        [motion startDeviceMotionUpdatesToQueue:NSOperationQueue.mainQueue withHandler:^(CMDeviceMotion *d, NSError *e) {
            if (!d) return;
            double t = d.timestamp, now = NSProcessInfo.processInfo.systemUptime;
            if (!count) first = t;
            else {
                gap = fmax(gap, t - last);
                pause = fmax(pause, now - arrival);
                late += t - last > 0.020;
            }
            last = t;
            arrival = now;
            count++;
        }];
        for (int delay = 3; delay <= 8; delay += 5) {
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, delay * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
                ARSession *current = session;
                ARFrame *f = current.currentFrame;
                ARCamera *c = f.camera;
                int fd = open("/dev/console", O_WRONLY | O_APPEND);
                dprintf(fd, "warsaw-ar: %ds %s frame=%d time=%.3f state=%ld reason=%ld points=%lu size=%.0fx%.0f focal=%.1f,%.1f center=%.1f,%.1f\n",
                        delay, class_getName(current.configuration.class), f != nil, f.timestamp,
                        (long)c.trackingState, (long)c.trackingStateReason, (unsigned long)f.rawFeaturePoints.count,
                        c.imageResolution.width, c.imageResolution.height, c.intrinsics.columns[0].x,
                        c.intrinsics.columns[1].y, c.intrinsics.columns[2].x, c.intrinsics.columns[2].y);
                if (delay == 8) {
                    [motion stopDeviceMotionUpdates];
                    dprintf(fd, "warsaw-ar: motion n=%u span=%.3f gap=%.1fms callbackGap=%.1fms late=%u motionTime=%.3f\n",
                            count, last-first, gap*1000, pause*1000, late, last);
                    NSError *err = nil;
                    OSLogStore *store = [OSLogStore storeWithScope:OSLogStoreCurrentProcessIdentifier error:&err];
                    OSLogEnumerator *logs = [store entriesEnumeratorWithOptions:0 position:[store positionWithDate:start] predicate:nil error:&err];
                    NSMutableSet *seen = [NSMutableSet set];
                    for (OSLogEntry *entry in logs) {
                        if (![entry isKindOfClass:OSLogEntryLog.class]) continue;
                        OSLogEntryLog *log = (OSLogEntryLog *)entry;
                        NSString *sub = log.subsystem.lowercaseString;
                        if (log.level < OSLogEntryLogLevelError || !([sub containsString:@"arkit"] ||
                            [sub containsString:@"coremotion"] || [sub containsString:@"core.motion"])) continue;
                        NSString *msg = log.formatString;
                        if (!msg.length || [seen containsObject:msg]) continue;
                        [seen addObject:msg];
                        dprintf(fd, "warsaw-ar: %.60s %.160s\n", sub.UTF8String, msg.UTF8String);
                        if (seen.count == 6) break;
                    }
                    dprintf(fd, "warsaw-ar: logStore=%ld unique=%lu\n", (long)err.code, (unsigned long)seen.count);
                }
                close(fd);
            });
        }
    });
}

__attribute__((constructor)) static void install(void)
{
    Method m = class_getInstanceMethod(ARSession.class, @selector(runWithConfiguration:options:));
    run = (void (*)(ARSession *, SEL, ARConfiguration *, ARSessionRunOptions))method_setImplementation(m, (IMP)observe);
}
#endif
