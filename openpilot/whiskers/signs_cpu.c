// The network for stop signs and lights on one of the 3X's big processor cores (WhiskersPilot).
//
// Beside the route model the graphics unit has no time left, but a big core does. This runs exactly what road_signs_1.onnx to _4.onnx need and nothing
// else: convolutions, depthwise ones, additions, doubling, and the last steps that make sigmoid, softmax and peaks. Numbers have half precision there, as
// on the graphics unit, and single precision on a PC. signs_cpu.py makes the plan it follows and calls it.
//
// Two threads share the rows of each operation, a few at a time: when something more important takes one of the cores, the other one does the rest.
//
// A picture is stored row by row, all channels of a pixel together, their number rounded up to a multiple of 16.
#define _GNU_SOURCE
#include <math.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#if defined(__ARM_FEATURE_FP16_VECTOR_ARITHMETIC)
#include <arm_neon.h>
typedef __fp16 T;
typedef float16x8_t V;
#define LOAD(p) vld1q_f16(p)
#define STORE(p, v) vst1q_f16(p, v)
#define ZERO() vdupq_n_f16(0)
#define MAX(a, b) vmaxq_f16(a, b)
#define ADD(a, b) vaddq_f16(a, b)
#define MLA(a, b, c) vfmaq_f16(a, b, c)
#define MLA_LANE(a, b, x, lane) vfmaq_laneq_f16(a, b, x, lane)
#else
#ifdef HALF  // what the 3X makes of it, slowly: for the test
typedef _Float16 T;
#else
typedef float T;
#endif
typedef T V __attribute__((vector_size(8 * sizeof(T)), aligned(sizeof(T))));
#define LOAD(p) (*(const V *)(p))
#define STORE(p, v) (*(V *)(p) = (v))
#define ZERO() ((V){0})
static inline V larger(V a, V b) { for (int i = 0; i < 8; i++) a[i] = a[i] > b[i] ? a[i] : b[i]; return a; }
#define MAX(a, b) larger(a, b)
#define ADD(a, b) ((a) + (b))
#define MLA(a, b, c) ((a) + (b) * (c))
#define MLA_LANE(a, b, x, lane) ((a) + (b) * (x)[lane])
#endif

#define UNROLL _Pragma("clang loop unroll(full)")
enum { CONV, DEPTHWISE, ADDITION, DOUBLE, FINISH };
enum { NR = 16, PIXELS = 8, DW_PIXELS = 4, PLANES = 6, ROWS = 4 };

typedef struct {
  int32_t kind, a, b, out;          // offsets into the arena, in numbers
  int32_t h, w, c;                  // of the input
  int32_t out_c, k, stride, relu;
  int32_t weights, bias;            // offsets into the plan's numbers
} Op;

typedef struct {
  int n, planes;                    // operations, and where the picture goes
  int h, w;                         // of the picture's planes
  Op *ops;
  T **packed, **bias;               // for each operation
  T *arena, *zeros, *patches;
  size_t patch;                     // numbers in the patches of one thread
  float *signs;                     // the output of the run at hand
  int threads, ending;
  pthread_t helper;
  pthread_barrier_t begin, end;     // of an operation
  const Op *op;                     // the one at hand, and the next of its rows
  atomic_int row;
} Net;

static int up(int n, int m) { return (n + m - 1) / m * m; }

static void *space(size_t numbers) {
  void *p = NULL;
  if (posix_memalign(&p, 64, numbers * sizeof(T) + 256)) return NULL;
  memset(p, 0, numbers * sizeof(T) + 256);
  return p;
}

void signs_free(Net *net) {
  if (!net) return;
  if (net->threads == 2) {
    net->ending = 1;
    pthread_barrier_wait(&net->begin);
    pthread_join(net->helper, NULL);
    pthread_barrier_destroy(&net->begin);
    pthread_barrier_destroy(&net->end);
  }
  for (int i = 0; i < net->n; i++) {
    if (net->packed) free(net->packed[i]);
    if (net->bias) free(net->bias[i]);
  }
  free(net->packed); free(net->bias); free(net->ops); free(net->arena); free(net->zeros); free(net->patches); free(net);
}

static void *help(void *net);

// cores: a bit for each core that the second thread may use, or 0 for no second thread. plan: how many operations, the arena's size, where the planes go, their height and width, then the operations. numbers: the weights as in the .onnx
Net *signs_load(const int32_t *plan, const float *numbers, uint32_t cores) {
  Net *net = calloc(1, sizeof(Net));
  if (!net) return NULL;
  net->n = plan[0]; net->planes = plan[2]; net->h = plan[3]; net->w = plan[4];
  net->ops = malloc(net->n * sizeof(Op));
  net->packed = calloc(net->n, sizeof(T *));
  net->bias = calloc(net->n, sizeof(T *));
  net->arena = space(plan[1]);
  if (!net->ops || !net->packed || !net->bias || !net->arena) { signs_free(net); return NULL; }
  memcpy(net->ops, plan + 5, net->n * sizeof(Op));
  size_t row = 0, patch = 0;
  for (int i = 0; i < net->n; i++) {
    const Op *o = &net->ops[i];
    if (o->kind != CONV && o->kind != DEPTHWISE) continue;
    const float *w = numbers + o->weights, *b = numbers + o->bias;
    int out_c = up(o->out_c, NR), taps = o->k * o->k;
    net->bias[i] = space(out_c);
    if (!net->bias[i]) { signs_free(net); return NULL; }
    for (int c = 0; c < o->out_c; c++) net->bias[i][c] = (T)b[c];
    if ((size_t)(o->w + 16) * up(o->c, NR) > row) row = (size_t)(o->w + 16) * up(o->c, NR);
    if (o->kind == DEPTHWISE) {  // for each 16 channels all taps
      T *to = net->packed[i] = space((size_t)out_c * taps);
      if (!to) { signs_free(net); return NULL; }
      for (int c = 0; c < o->out_c; c++)
        for (int t = 0; t < taps; t++) to[(c / NR * taps + t) * NR + c % NR] = (T)w[c * taps + t];
    } else {  // for each 16 outputs all inputs, in the order of a patch: tap by tap, each with all of its channels
      int each = o->k == 1 ? up(o->c, 8) : o->c, in = up(each * taps, 8);
      if ((size_t)in * PIXELS > patch) patch = (size_t)in * PIXELS;
      T *to = net->packed[i] = space((size_t)out_c * in);
      if (!to) { signs_free(net); return NULL; }
      for (int n = 0; n < o->out_c; n++)
        for (int c = 0; c < o->c; c++)
          for (int t = 0; t < taps; t++) to[((size_t)n / NR * in + t * each + c) * NR + n % NR] = (T)w[(n * o->c + c) * taps + t];
    }
  }
  net->zeros = space(row);
  net->patch = up(patch + PIXELS, 64);
  net->patches = space(2 * net->patch);
  if (!net->zeros || !net->patches) { signs_free(net); return NULL; }
  net->threads = 1;
  if (cores) {
    pthread_barrier_init(&net->begin, NULL, 2);
    pthread_barrier_init(&net->end, NULL, 2);
    pthread_attr_t attr;  // ordinary priority, whatever the caller has: nothing on these cores may wait for this
    struct sched_param usual = {0};
    pthread_attr_init(&attr);
    pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&attr, SCHED_OTHER);
    pthread_attr_setschedparam(&attr, &usual);
    cpu_set_t allowed;
    CPU_ZERO(&allowed);
    for (int c = 0; c < 32; c++) if (cores >> c & 1) CPU_SET(c, &allowed);
    if (pthread_create(&net->helper, &attr, help, net) == 0) {
      net->threads = 2;
      pthread_setaffinity_np(net->helper, sizeof(allowed), &allowed);
    }
    pthread_attr_destroy(&attr);
  }
  return net;
}

// 8 pixels, 16 outputs, all inputs
static inline void multiply(const T *const *in, int channels, const T *w, const T *bias, int relu, T *const *out) {
  V lo[PIXELS], hi[PIXELS];
  UNROLL for (int p = 0; p < PIXELS; p++) { lo[p] = LOAD(bias); hi[p] = LOAD(bias + 8); }
  for (int c = 0; c < channels; c += 8, w += 8 * NR) {
    V x[PIXELS];
    UNROLL for (int p = 0; p < PIXELS; p++) x[p] = LOAD(in[p] + c);
#define STEP(lane) { V wl = LOAD(w + lane * NR), wh = LOAD(w + lane * NR + 8); \
    UNROLL for (int p = 0; p < PIXELS; p++) { lo[p] = MLA_LANE(lo[p], wl, x[p], lane); hi[p] = MLA_LANE(hi[p], wh, x[p], lane); } }
    STEP(0) STEP(1) STEP(2) STEP(3) STEP(4) STEP(5) STEP(6) STEP(7)
#undef STEP
  }
  UNROLL for (int p = 0; p < PIXELS; p++) {
    STORE(out[p], relu ? MAX(lo[p], ZERO()) : lo[p]);
    STORE(out[p] + 8, relu ? MAX(hi[p], ZERO()) : hi[p]);
  }
}

static void conv(Net *net, const Op *o, const T *w, const T *bias, T *patches, int first, int last) {
  const T *a = net->arena + o->a;
  T *out = net->arena + o->out;
  int c = up(o->c, NR), out_c = up(o->out_c, NR), pad = o->k / 2;
  int out_w = (o->w + o->stride - 1) / o->stride;
  int each = o->k == 1 ? up(o->c, 8) : o->c, channels = up(each * o->k * o->k, 8);
  T beyond[PIXELS * NR];
  for (int y = first; y < last; y++) {
    for (int x = 0; x < out_w; x += PIXELS) {
      const T *in[PIXELS];
      T *to[PIXELS];
      for (int p = 0; p < PIXELS; p++) {
        int at = x + p < out_w ? x + p : out_w - 1;
        if (o->k == 1) {
          in[p] = a + ((size_t)y * o->w + at) * c;
        } else {
          T *patch = patches + p * channels;
          in[p] = patch;
          for (int ky = 0; ky < o->k; ky++) {
            int sy = y * o->stride + ky - pad;
            for (int kx = 0; kx < o->k; kx++, patch += each) {
              int sx = at * o->stride + kx - pad;
              const T *from = sy < 0 || sy >= o->h || sx < 0 || sx >= o->w ? net->zeros : a + ((size_t)sy * o->w + sx) * c;
              for (int n = 0; n < each; n += 8) STORE(patch + n, LOAD(from + n));  // what is too much of it, the next one writes over
            }
          }
        }
      }
      for (int n = 0; n < out_c; n += NR) {
        for (int p = 0; p < PIXELS; p++) to[p] = x + p < out_w ? out + ((size_t)y * out_w + x + p) * out_c + n : beyond + p * NR;
        multiply(in, channels, w + (size_t)n * channels, bias + n, o->relu, to);
      }
    }
  }
}

static void depthwise(Net *net, const Op *o, const T *w, const T *bias, int first, int last) {
  const T *a = net->arena + o->a;
  T *out = net->arena + o->out;
  int c = up(o->c, NR), k = o->k, pad = k / 2, taps = k * k;
  int out_w = (o->w + o->stride - 1) / o->stride, next = o->stride * c;
  for (int y = first; y < last; y++) {
    const T *rows[8];
    for (int r = 0; r < k; r++) {
      int sy = y * o->stride + r - pad;
      rows[r] = sy < 0 || sy >= o->h ? NULL : a + (size_t)sy * o->w * c;
    }
    for (int x = 0; x < out_w;) {
      int left = x * o->stride - pad, inside = left >= 0 && (x + DW_PIXELS - 1) * o->stride + k - pad <= o->w && x + DW_PIXELS <= out_w;
      T *to = out + ((size_t)y * out_w + x) * c;
      if (inside) {
        for (int n = 0; n < c; n += NR) {
          V lo[DW_PIXELS], hi[DW_PIXELS];
          const T *weight = w + (size_t)n * taps;
          UNROLL for (int p = 0; p < DW_PIXELS; p++) { lo[p] = LOAD(bias + n); hi[p] = LOAD(bias + n + 8); }
          for (int r = 0; r < k; r++) {
            if (!rows[r]) { weight += k * NR; continue; }
            const T *from = rows[r] + (size_t)left * c + n;
            for (int t = 0; t < k; t++, weight += NR, from += c) {
              V wl = LOAD(weight), wh = LOAD(weight + 8);
              UNROLL for (int p = 0; p < DW_PIXELS; p++) { lo[p] = MLA(lo[p], wl, LOAD(from + p * next)); hi[p] = MLA(hi[p], wh, LOAD(from + p * next + 8)); }
            }
          }
          UNROLL for (int p = 0; p < DW_PIXELS; p++) {
            STORE(to + p * c + n, o->relu ? MAX(lo[p], ZERO()) : lo[p]);
            STORE(to + p * c + n + 8, o->relu ? MAX(hi[p], ZERO()) : hi[p]);
          }
        }
        x += DW_PIXELS;
        continue;
      }
      for (int n = 0; n < c; n += 8) {  // one pixel, near the edge
        V sum = LOAD(bias + n);
        const T *weight = w + (size_t)(n / NR) * taps * NR + n % NR;
        for (int r = 0; r < k; r++)
          for (int t = 0; t < k; t++, weight += NR)
            if (rows[r] && left + t >= 0 && left + t < o->w) sum = MLA(sum, LOAD(weight), LOAD(rows[r] + (size_t)(left + t) * c + n));
        STORE(to + n, o->relu ? MAX(sum, ZERO()) : sum);
      }
      x++;
    }
  }
}

static void addition(Net *net, const Op *o, int first, int last) {
  const T *a = net->arena + o->a, *b = net->arena + o->b;
  T *out = net->arena + o->out;
  size_t row = (size_t)o->w * up(o->c, NR);
  for (size_t i = first * row; i < last * row; i += 8) STORE(out + i, ADD(LOAD(a + i), LOAD(b + i)));
}

// each pixel becomes 2 x 2, and b is added
static void doubled(Net *net, const Op *o, int first, int last) {
  const T *a = net->arena + o->a, *b = net->arena + o->b;
  T *out = net->arena + o->out;
  int c = up(o->c, NR);
  for (int y = first; y < last; y++)
    for (int x = 0; x < 2 * o->w; x++) {
      const T *from = a + ((size_t)(y / 2) * o->w + x / 2) * c;
      size_t at = ((size_t)y * 2 * o->w + x) * c;
      for (int n = 0; n < c; n += 8) STORE(out + at + n, ADD(LOAD(from + n), LOAD(b + at + n)));
    }
}

// what is left after the last convolutions: 2 for how sure, 4 for the lamps, 4 for the box, made into the network's output
static void finish(Net *net, const Op *o, float *signs, int first, int last) {
  const T *a = net->arena + o->a;
  size_t cells = (size_t)o->h * o->w;
  int c = up(o->c, NR);
  for (int y = first; y < last; y++)
    for (int x = 0; x < o->w; x++) {
      size_t i = (size_t)y * o->w + x;
      const T *cell = a + i * c;
      int found = 0;
      for (int n = 0; n < 2; n++) {
        int peak = 1;
        for (int v = y - 1; v <= y + 1 && peak; v++)
          for (int u = x - 1; u <= x + 1; u++)
            if (v >= 0 && v < o->h && u >= 0 && u < o->w && a[((size_t)v * o->w + u) * c + n] > cell[n]) peak = 0;
        signs[n * cells + i] = peak ? 1.0f / (1.0f + expf(-(float)cell[n])) : 0.0f;
        found |= peak;
      }
      if (!found) {  // nobody reads the rest of it
        for (int n = 2; n < 10; n++) signs[n * cells + i] = 0.0f;
        continue;
      }
      float top = (float)cell[2], sum = 0;
      for (int n = 3; n < 6; n++) top = fmaxf(top, (float)cell[n]);
      for (int n = 2; n < 6; n++) sum += signs[n * cells + i] = expf((float)cell[n] - top);
      for (int n = 2; n < 6; n++) signs[n * cells + i] /= sum;
      for (int n = 6; n < 10; n++) signs[n * cells + i] = (float)o->out_c * (fmaxf((float)cell[n], 0) + log1pf(expf(-fabsf((float)cell[n]))));
    }
}

// The camera's picture (NV12) as six planes. rows, columns: which row and column of the brightness each of the planes' 2 x 2 pixels comes from;
// color_rows, color_columns: the same for the color, by pairs
void signs_picture(Net *net, const uint8_t *luma, const uint8_t *color, int stride, const int32_t *rows, const int32_t *columns,
                   const int32_t *color_rows, const int32_t *color_columns) {
  T *to = net->arena + net->planes;
  for (int y = 0; y < net->h; y++) {
    const uint8_t *top = luma + (size_t)rows[2 * y] * stride, *low = luma + (size_t)rows[2 * y + 1] * stride, *uv = color + (size_t)color_rows[y] * stride;
    for (int x = 0; x < net->w; x++, to += NR) {
      int left = columns[2 * x], right = columns[2 * x + 1], pair = 2 * color_columns[x];
      to[0] = top[left]; to[1] = low[left]; to[2] = top[right]; to[3] = low[right];
      to[4] = uv[pair]; to[5] = uv[pair + 1];
    }
  }
}

// The same from planes that are there already, 6 x height x width
void signs_planes(Net *net, const float *planes) {
  T *to = net->arena + net->planes;
  size_t cells = (size_t)net->h * net->w;
  for (size_t i = 0; i < cells; i++)
    for (int n = 0; n < PLANES; n++) to[i * NR + n] = (T)planes[n * cells + i];
}

// Rows of the operation at hand, until there are none left
static void work(Net *net, int thread) {
  const Op *o = net->op;
  int i = (int)(o - net->ops), rows = o->kind == DOUBLE ? 2 * o->h : o->kind == CONV || o->kind == DEPTHWISE ? (o->h + o->stride - 1) / o->stride : o->h;
  for (int first; (first = atomic_fetch_add(&net->row, ROWS)) < rows;) {
    int last = first + ROWS < rows ? first + ROWS : rows;
    switch (o->kind) {
      case CONV: conv(net, o, net->packed[i], net->bias[i], net->patches + thread * net->patch, first, last); break;
      case DEPTHWISE: depthwise(net, o, net->packed[i], net->bias[i], first, last); break;
      case ADDITION: addition(net, o, first, last); break;
      case DOUBLE: doubled(net, o, first, last); break;
      default: finish(net, o, net->signs, first, last);
    }
  }
}

static void *help(void *of) {
  struct sched_param none = {0};  // only when nothing else wants the core, see signsd.py. pthread_attr_setschedpolicy doesn't know SCHED_IDLE
  sched_setscheduler(0, SCHED_IDLE, &none);
  Net *net = of;
  for (;;) {
    pthread_barrier_wait(&net->begin);
    if (net->ending) return NULL;
    work(net, 1);
    pthread_barrier_wait(&net->end);
  }
}

// All of it. The picture is used up
void signs_run(Net *net, float *signs) {
  net->signs = signs;
  for (int i = 0; i < net->n; i++) {
    net->op = &net->ops[i];
    atomic_store(&net->row, 0);
    if (net->threads == 2) pthread_barrier_wait(&net->begin);
    work(net, 0);
    if (net->threads == 2) pthread_barrier_wait(&net->end);
  }
}
