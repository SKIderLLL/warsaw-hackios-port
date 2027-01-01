#import <CoreLocation/CoreLocation.h>
#import <CoreMotion/CoreMotion.h>
#import <UIKit/UIKit.h>
#include <stdio.h>
#include <fcntl.h>
#include <unistd.h>
static int console;

@interface WarsawHeading : NSObject <CLLocationManagerDelegate>
@end
static int headings, valid, mag, gyro, motion;
@implementation WarsawHeading
- (void)locationManager:(CLLocationManager *)manager didUpdateHeading:(CLHeading *)h {
    if (headings++ == 0)
        dprintf(console, "warsaw-heading: first magnetic=%.1f accuracy=%.1f\n", h.magneticHeading, h.headingAccuracy);
    valid += h.headingAccuracy >= 0;
}
- (void)locationManager:(CLLocationManager *)manager didFailWithError:(NSError *)error {
    dprintf(console, "warsaw-heading: CL error=%ld\n", (long)error.code);
}
@end

__attribute__((constructor)) static void observeCompass(void) {
    console = open("/dev/console", O_WRONLY | O_APPEND);
    dprintf(console, "warsaw-heading: loaded\n");
    dispatch_async(dispatch_get_main_queue(), ^{
        NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
        __block id token;
        token = [center addObserverForName:UIApplicationDidBecomeActiveNotification object:nil
                                    queue:nil usingBlock:^(NSNotification *note) {
            [center removeObserver:token];
            token = nil;
            CMMotionManager *cm = [CMMotionManager new];
            CLLocationManager *cl = [CLLocationManager new];
            WarsawHeading *sink = [WarsawHeading new];
            cl.delegate = sink;
            dprintf(console, "warsaw-heading: heading=%d auth=%d mag=%d gyro=%d motion=%d frames=%lu\n",
                    CLLocationManager.headingAvailable, cl.authorizationStatus, cm.magnetometerAvailable,
                    cm.gyroAvailable, cm.deviceMotionAvailable, (unsigned long)CMMotionManager.availableAttitudeReferenceFrames);
            [cl startUpdatingHeading];
            NSOperationQueue *q = NSOperationQueue.mainQueue;
            cm.magnetometerUpdateInterval = cm.gyroUpdateInterval = cm.deviceMotionUpdateInterval = 0.05;
            __block double low = 1e6, high = -1e6, rotation = 0;
            [cm startMagnetometerUpdatesToQueue:q withHandler:^(CMMagnetometerData *m, NSError *e) {
                if (!m) return;
                mag++;
                low = fmin(low, m.magneticField.x);
                high = fmax(high, m.magneticField.x);
            }];
            [cm startGyroUpdatesToQueue:q withHandler:^(CMGyroData *g, NSError *e) { gyro += g != nil; }];
            [cm startDeviceMotionUpdatesToQueue:q withHandler:^(CMDeviceMotion *d, NSError *e) {
                if (!d) return;
                motion++;
                rotation = fmax(rotation, fabs(d.rotationRate.z));
            }];
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 15 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
                dprintf(console, "warsaw-heading: mag=%d deltaX=%.1f gyro=%d motion=%d peakZ=%.2f headings=%d valid=%d\n",
                        mag, mag ? high - low : 0, gyro, motion, rotation, headings, valid);
                [cm stopMagnetometerUpdates];
                [cm stopGyroUpdates];
                [cm stopDeviceMotionUpdates];
                [cl stopUpdatingHeading];
                cl.delegate = nil;
                (void)[sink self];
                close(console);
            });
        }];
    });
}
