// Slow motion for a whole process tree (WhiskersPilot): every clock runs at SLOW_CLOCK_RATE of real time and every wait takes
// as much longer, so the simulator keeps its 20 frames a second, by its own clocks, on a busy PC. See sim_drive.py --rate.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <semaphore.h>
#include <stdlib.h>
#include <sys/epoll.h>
#include <sys/select.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

typedef long long ns_t;
static double rate = 1.0;
static ns_t base_real, base_mono, base_boot;  // where fake and real time meet, the same in every process

static ns_t to_ns(const struct timespec *t) { return t->tv_sec * 1000000000LL + t->tv_nsec; }
static struct timespec to_ts(ns_t n) { if (n < 0) n = 0; return (struct timespec){n / 1000000000LL, n % 1000000000LL}; }
static ns_t env_ns(const char *name) { const char *v = getenv(name); return v ? atoll(v) : 0; }

__attribute__((constructor(101))) static void setup(void) {
  const char *v = getenv("SLOW_CLOCK_RATE");
  base_real = env_ns("SLOW_CLOCK_REAL"); base_mono = env_ns("SLOW_CLOCK_MONO"); base_boot = env_ns("SLOW_CLOCK_BOOT");
  if (v && base_mono) rate = atof(v);
}

static ns_t *base_of(clockid_t c) {
  switch (c) {
    case CLOCK_REALTIME: case CLOCK_REALTIME_COARSE: return &base_real;
    case CLOCK_MONOTONIC: case CLOCK_MONOTONIC_RAW: case CLOCK_MONOTONIC_COARSE: return &base_mono;
    case CLOCK_BOOTTIME: return &base_boot;
    default: return NULL;  // CPU time stays real
  }
}

int clock_gettime(clockid_t c, struct timespec *t) {
  int r = syscall(SYS_clock_gettime, c, t);
  ns_t *b = base_of(c);
  if (r == 0 && b && rate != 1.0) *t = to_ts(*b + (ns_t)((to_ns(t) - *b) * rate));
  return r;
}
int gettimeofday(struct timeval *tv, void *tz) {
  struct timespec t; clock_gettime(CLOCK_REALTIME, &t);
  if (tv) { tv->tv_sec = t.tv_sec; tv->tv_usec = t.tv_nsec / 1000; }
  return 0;
}
time_t time(time_t *out) { struct timespec t; clock_gettime(CLOCK_REALTIME, &t); if (out) *out = t.tv_sec; return t.tv_sec; }

static struct timespec real_deadline(clockid_t c, const struct timespec *t) {
  ns_t *b = base_of(c);
  return b ? to_ts(*b + (ns_t)((to_ns(t) - *b) / rate)) : *t;
}
static struct timespec longer(const struct timespec *t) { return to_ts((ns_t)(to_ns(t) / rate)); }

int clock_nanosleep(clockid_t c, int flags, const struct timespec *t, struct timespec *left) {
  struct timespec w = (flags & TIMER_ABSTIME) ? real_deadline(c, t) : longer(t), l = {0};
  long r = syscall(SYS_clock_nanosleep, c, flags, &w, &l);
  int e = r ? errno : 0;
  if (e == EINTR && left && !(flags & TIMER_ABSTIME)) *left = to_ts((ns_t)(to_ns(&l) * rate));
  return e;
}
int nanosleep(const struct timespec *t, struct timespec *left) {
  int e = clock_nanosleep(CLOCK_MONOTONIC, 0, t, left);
  if (e) { errno = e; return -1; }
  return 0;
}
int usleep(useconds_t us) { struct timespec t = to_ts(us * 1000LL); return nanosleep(&t, NULL); }
unsigned sleep(unsigned s) { struct timespec t = {s, 0}, l = {0}; return nanosleep(&t, &l) ? l.tv_sec : 0; }

#define REAL(name) ({ static __typeof__(&name) f; if (!f) f = (__typeof__(&name))dlsym(RTLD_NEXT, #name); f; })
static int longer_ms(int ms) { return ms > 0 ? (int)(ms / rate) : ms; }
int poll(struct pollfd *f, nfds_t n, int ms) { return REAL(poll)(f, n, longer_ms(ms)); }
int ppoll(struct pollfd *f, nfds_t n, const struct timespec *t, const sigset_t *s) {
  struct timespec w; if (t) w = longer(t);
  return REAL(ppoll)(f, n, t ? &w : NULL, s);
}
int epoll_wait(int e, struct epoll_event *v, int n, int ms) { return REAL(epoll_wait)(e, v, n, longer_ms(ms)); }
int select(int n, fd_set *r, fd_set *w, fd_set *x, struct timeval *t) {
  struct timeval l; if (t) { ns_t v = (ns_t)((t->tv_sec * 1000000LL + t->tv_usec) / rate); l = (struct timeval){v / 1000000, v % 1000000}; }
  return REAL(select)(n, r, w, x, t ? &l : NULL);
}
int sem_timedwait(sem_t *s, const struct timespec *t) { struct timespec w = real_deadline(CLOCK_REALTIME, t); return REAL(sem_timedwait)(s, &w); }
int sem_clockwait(sem_t *s, clockid_t c, const struct timespec *t) { struct timespec w = real_deadline(c, t); return REAL(sem_clockwait)(s, c, &w); }
int pthread_cond_clockwait(pthread_cond_t *v, pthread_mutex_t *m, clockid_t c, const struct timespec *t) {
  struct timespec w = real_deadline(c, t); return REAL(pthread_cond_clockwait)(v, m, c, &w);
}
int pthread_cond_timedwait(pthread_cond_t *v, pthread_mutex_t *m, const struct timespec *t) {
  // the condition knows its clock; a date after 2001 can only be wall time
  struct timespec w = real_deadline(t->tv_sec > 1000000000 ? CLOCK_REALTIME : CLOCK_MONOTONIC, t);
  return REAL(pthread_cond_timedwait)(v, m, &w);
}
