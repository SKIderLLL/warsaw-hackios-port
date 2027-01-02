#ifdef WARSAW_PANEL
#import <ARKit/ARKit.h>
#import <objc/runtime.h>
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
