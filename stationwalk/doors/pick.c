/* Picks the railway out of an OpenStreetMap extract (.osm.pbf), with coordinates on every way.

     cc -O2 -o pick pick.c -lz -lpthread
     ./pick EXTRACT.osm.pbf rail.opl fences.opl      (prints the time the data was current)

   The output is osmium's OPL text with locations on ways, so osmium-tool can stand in for
   this program (tags-filter after add-locations-to-ways). It relies on the order every
   Geofabrik extract has: nodes, then ways, then relations, each by id.

   rail.opl    railway=*, platforms, stop positions and stations; the outlines of platforms
               drawn as relations; and stop areas
   fences.opl  barrier=fence, wall and the like: lines somebody can't walk through */
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

#define THREADS 4
typedef struct { const uint8_t *p, *e; } Buf;
typedef struct { off_t at; uint32_t size; } Blob;
typedef struct { char *s; size_t n, cap; } Text;
typedef struct { int64_t *v; size_t n, cap; } Ids;

static int fd;
static Blob *blobs; static size_t nblobs; static uint64_t current;

static void die(const char *m) { fprintf(stderr, "pick: %s\n", m); exit(1); }
static uint64_t varint(Buf *b) {
  uint64_t v = 0; int s = 0;
  while (b->p < b->e) { uint8_t c = *b->p++; v |= (uint64_t)(c & 127) << s; if (!(c & 128)) return v; s += 7; }
  return v;
}
static int64_t zig(uint64_t v) { return (int64_t)(v >> 1) ^ -(int64_t)(v & 1); }
/* The next field: its number, with *in set to its bytes or *num to its value. 0 at the end. */
static int field(Buf *b, Buf *in, uint64_t *num) {
  if (b->p >= b->e) return 0;
  uint64_t k = varint(b);
  switch (k & 7) {
    case 0: *num = varint(b); break;
    case 1: b->p += 8; break;
    case 5: b->p += 4; break;
    case 2: { uint64_t n = varint(b); if (n > (uint64_t)(b->e - b->p)) die("broken file"); in->p = b->p; in->e = b->p += n; break; }
    default: die("unknown field");
  }
  return (int)(k >> 3);
}
static void add(Text *t, const char *s, size_t n) {
  if (t->n + n + 1 > t->cap) { t->cap = (t->cap + n) * 2 + 4096; if (!(t->s = realloc(t->s, t->cap))) die("memory"); }
  memcpy(t->s + t->n, s, n); t->n += n;
}
static void addf(Text *t, const char *f, int64_t v) { char x[40]; add(t, x, snprintf(x, sizeof x, f, (long long)v)); }
static void escaped(Text *t, Buf s) {
  for (; s.p < s.e; s.p++) {
    if (*s.p <= 32 || *s.p == 127 || strchr("%,=@", *s.p)) { char x[8]; add(t, x, snprintf(x, sizeof x, "%%%x%%", *s.p)); }
    else add(t, (const char *)s.p, 1);
  }
}
static void degrees(Text *t, int64_t v) { /* v in 1e-7 degrees */
  char x[32]; int64_t a = v < 0 ? -v : v;
  add(t, x, snprintf(x, sizeof x, "%s%lld.%07lld", v < 0 ? "-" : "", (long long)(a / 10000000), (long long)(a % 10000000)));
}
static void push(Ids *l, int64_t v) {
  if (l->n == l->cap) { l->cap = l->cap * 2 + 1024; if (!(l->v = realloc(l->v, l->cap * 8))) die("memory"); }
  l->v[l->n++] = v;
}
static int cmp(const void *a, const void *b) { int64_t x = *(int64_t *)a, y = *(int64_t *)b; return (x > y) - (x < y); }
static void sortset(Ids *l) {
  qsort(l->v, l->n, 8, cmp);
  size_t m = 0;
  for (size_t i = 0; i < l->n; i++) if (!m || l->v[m - 1] != l->v[i]) l->v[m++] = l->v[i];
  l->n = m;
}
static long find(const Ids *l, int64_t v) {
  size_t a = 0, b = l->n;
  while (a < b) { size_t m = (a + b) / 2; if (l->v[m] < v) a = m + 1; else b = m; }
  return a < l->n && l->v[a] == v ? (long)a : -1;
}

/* One block: its text table and its groups. */
typedef struct { uint8_t *raw; Buf all; Buf *str; size_t nstr; int64_t gran, lat0, lon0; } Block;
static void open_block(size_t i, Block *k) {
  uint8_t *in = malloc(blobs[i].size);
  if (!in || pread(fd, in, blobs[i].size, blobs[i].at) != (ssize_t)blobs[i].size) die("read");
  Buf b = {in, in + blobs[i].size}, f = {0}, z = {0}, plain = {0}; uint64_t v = 0, size = 0; int n;
  while ((n = field(&b, &f, &v))) { if (n == 1) plain = f; if (n == 2) size = v; if (n == 3) z = f; }
  memset(k, 0, sizeof *k); k->gran = 100;
  if (z.p) {
    uLongf out = size; k->raw = malloc(size);
    if (uncompress(k->raw, &out, z.p, z.e - z.p) != Z_OK) die("unzip");
  } else if (plain.p) { size = plain.e - plain.p; k->raw = malloc(size); memcpy(k->raw, plain.p, size); }
  else die("a compression this program doesn't know");
  free(in);
  k->all.p = k->raw; k->all.e = k->raw + size;
  b = k->all;
  while ((n = field(&b, &f, &v))) {
    if (n == 1) {
      Buf s; size_t cap = 0;
      while ((n = field(&f, &s, &v))) if (n == 1) {
        if (k->nstr == cap) k->str = realloc(k->str, (cap = cap * 2 + 256) * sizeof(Buf));
        k->str[k->nstr++] = s;
      }
    } else if (n == 17) k->gran = v; else if (n == 19) k->lat0 = v; else if (n == 20) k->lon0 = v;
  }
}
static void close_block(Block *k) { free(k->raw); free(k->str); }
static int is(Block *k, uint64_t i, const char *s) {
  size_t n = strlen(s); return i < k->nstr && (size_t)(k->str[i].e - k->str[i].p) == n && !memcmp(k->str[i].p, s, n);
}
static int among(Block *k, uint64_t i, const char *const *l) { for (; *l; l++) if (is(k, i, *l)) return 1; return 0; }

enum { RAIL = 1, FENCE = 2, AREA = 4 };
static int wanted(Block *k, uint64_t key, uint64_t val) {
  static const char *const pt[] = {"platform", "stop_position", "station", 0};
  static const char *const br[] = {"fence", "wall", "railing", "guard_rail", "handrail", "retaining_wall", "city_wall", "hedge", "yes", 0};
  if (is(k, key, "railway")) return RAIL;
  if (is(k, key, "highway") && is(k, val, "platform")) return RAIL;
  if (is(k, key, "public_transport")) return among(k, val, pt) ? RAIL : is(k, val, "stop_area") ? AREA : 0;
  if (is(k, key, "barrier") && among(k, val, br)) return FENCE;
  return 0;
}

static Ids members, need;      /* outline ways of relations; nodes whose place is needed */
static int32_t *lats, *lons;
typedef struct { size_t from, to, step; int pass; Text rail, fence; Ids need; } Job;

static void tags(Text *t, Block *k, Buf keys, Buf vals) {
  add(t, " T", 2);
  for (int first = 1; keys.p < keys.e; first = 0) {
    uint64_t a = varint(&keys), b = varint(&vals);
    if (!first) add(t, ",", 1);
    escaped(t, k->str[a]); add(t, "=", 1); escaped(t, k->str[b]);
  }
}
static void ways(Block *k, Buf g, Job *j) {
  Buf w; uint64_t v; int n;
  while ((n = field(&g, &w, &v))) {
    if (n != 3) continue;
    Buf f = {0}, keys = {0}, vals = {0}, refs = {0}; uint64_t id = 0;
    while ((n = field(&w, &f, &v))) { if (n == 1) id = v; if (n == 2) keys = f; if (n == 3) vals = f; if (n == 8) refs = f; }
    Buf a = keys, b = vals; int what = 0;
    while (a.p < a.e) { uint64_t x = varint(&a), y = varint(&b); what |= wanted(k, x, y); }
    if (find(&members, id) >= 0) what |= RAIL;
    what &= RAIL | FENCE;
    if (!what) continue;
    int64_t at = 0;
    if (j->pass == 1) { while (refs.p < refs.e) push(&j->need, at += zig(varint(&refs))); continue; }
    Text *t = what & RAIL ? &j->rail : &j->fence;
    addf(t, "w%lld", id); tags(t, k, keys, vals); add(t, " N", 2);
    for (int first = 1; refs.p < refs.e; first = 0) {
      at += zig(varint(&refs)); long i = find(&need, at);
      if (!first) add(t, ",", 1);
      addf(t, "n%lld", at);
      if (i >= 0 && lats[i] != INT32_MAX) { add(t, "x", 1); degrees(t, lons[i]); add(t, "y", 1); degrees(t, lats[i]); }
    }
    add(t, "\n", 1);
  }
}
static void dense(Block *k, Buf d, Job *j) {
  Buf f, ids = {0}, la = {0}, lo = {0}, kv = {0}; uint64_t v; int n;
  while ((n = field(&d, &f, &v))) { if (n == 1) ids = f; if (n == 8) la = f; if (n == 9) lo = f; if (n == 10) kv = f; }
  int64_t id = 0, y = 0, x = 0;
  while (ids.p < ids.e) {
    id += zig(varint(&ids)); y += zig(varint(&la)); x += zig(varint(&lo));
    int64_t Y = (k->lat0 + k->gran * y) / 100, X = (k->lon0 + k->gran * x) / 100;
    long i = find(&need, id);
    if (i >= 0) { lats[i] = (int32_t)Y; lons[i] = (int32_t)X; }
    Buf from = kv; int what = 0; uint64_t key;
    while (kv.p < kv.e && (key = varint(&kv))) what |= wanted(k, key, varint(&kv));
    if (what & RAIL) {
      Text *t = &j->rail; addf(t, "n%lld", id); add(t, " T", 2);
      for (int first = 1; from.p < from.e && (key = varint(&from)); first = 0) {
        uint64_t val = varint(&from);
        if (!first) add(t, ",", 1);
        escaped(t, k->str[key]); add(t, "=", 1); escaped(t, k->str[val]);
      }
      add(t, " x", 2); degrees(t, X); add(t, " y", 2); degrees(t, Y); add(t, "\n", 1);
    }
  }
}
static void *work(void *arg) {
  Job *j = arg;
  for (size_t i = j->from; i < j->to; i += j->step) {
    Block k; open_block(i, &k);
    Buf b = k.all, g, d; uint64_t v; int n;
    while ((n = field(&b, &g, &v))) if (n == 2) {
      if (j->pass != 2) ways(&k, g, j);
      else { Buf h = g; while ((n = field(&h, &d, &v))) if (n == 2) dense(&k, d, j); else if (n == 1) die("nodes one by one: not written for that"); }
    }
    close_block(&k);
  }
  return 0;
}
static void run(Job *jobs, int pass, size_t from, size_t to) {
  pthread_t t[THREADS];
  for (int i = 0; i < THREADS; i++) {
    size_t n = to - from; jobs[i] = (Job){.from = from + n * i / THREADS, .to = from + n * (i + 1) / THREADS, .step = 1, .pass = pass};
    pthread_create(&t[i], 0, work, &jobs[i]);
  }
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
}
static void save(Job *jobs, FILE *rail, FILE *fence) {
  for (int i = 0; i < THREADS; i++) {
    fwrite(jobs[i].rail.s, 1, jobs[i].rail.n, rail); fwrite(jobs[i].fence.s, 1, jobs[i].fence.n, fence);
    free(jobs[i].rail.s); free(jobs[i].fence.s);
  }
}
/* What a block starts with: 1 nodes, 3 ways, 4 relations. */
static int kind(size_t i) {
  Block k; open_block(i, &k);
  Buf b = k.all, g, d; uint64_t v; int n, r = 0;
  while (!r && (n = field(&b, &g, &v))) if (n == 2 && (n = field(&g, &d, &v))) r = n == 2 ? 1 : n;
  close_block(&k); return r;
}
static size_t first(int what) { size_t a = 0, b = nblobs; while (a < b) { size_t m = (a + b) / 2; if (kind(m) < what) a = m + 1; else b = m; } return a; }

int main(int argc, char **argv) {
  if (argc != 4) die("usage: pick EXTRACT.osm.pbf rail.opl fences.opl");
  if ((fd = open(argv[1], O_RDONLY)) < 0) die("can't open the extract");
  struct stat st; fstat(fd, &st); size_t cap = 0;
  for (off_t at = 0; at < st.st_size;) {
    uint8_t h[300]; if (pread(fd, h, 4, at) != 4) die("read");
    uint32_t n = h[0] << 24 | h[1] << 16 | h[2] << 8 | h[3]; if (n > sizeof h || pread(fd, h, n, at + 4) != n) die("header");
    Buf b = {h, h + n}, f = {0}, type = {0}; uint64_t v = 0, size = 0; int k;
    while ((k = field(&b, &f, &v))) { if (k == 1) type = f; if (k == 3) size = v; }
    if (type.e - type.p == 7 && !memcmp(type.p, "OSMData", 7)) {
      if (nblobs == cap) blobs = realloc(blobs, (cap = cap * 2 + 1024) * sizeof(Blob));
      blobs[nblobs++] = (Blob){at + 4 + n, (uint32_t)size};
    }
    else if (type.e - type.p == 9 && !memcmp(type.p, "OSMHeader", 9)) {
      Blob one = {at + 4 + n, (uint32_t)size}, *all = blobs; blobs = &one;
      Block h; open_block(0, &h); blobs = all;
      Buf c = h.all, x = {0}; uint64_t y = 0;
      while ((k = field(&c, &x, &y))) if (k == 32) current = y;
      close_block(&h);
    }
    at += 4 + n + size;
  }
  size_t w0 = first(3), r0 = first(4);
  fprintf(stderr, "%zu blocks: ways from %zu, relations from %zu\n", nblobs, w0, r0);
  FILE *rail = fopen(argv[2], "w"), *fence = fopen(argv[3], "w"); if (!rail || !fence) die("can't write");
  Text rels = {0};
  for (size_t i = r0; i < nblobs; i++) {
    Block k; open_block(i, &k);
    Buf b = k.all, g, r; uint64_t v; int n;
    while ((n = field(&b, &g, &v))) if (n == 2) while ((n = field(&g, &r, &v))) if (n == 4) {
      Buf f = {0}, keys = {0}, vals = {0}, roles = {0}, ids = {0}, types = {0}; uint64_t id = 0;
      while ((n = field(&r, &f, &v))) {
        if (n == 1) id = v; if (n == 2) keys = f; if (n == 3) vals = f; if (n == 8) roles = f; if (n == 9) ids = f; if (n == 10) types = f;
      }
      Buf a = keys, c = vals; int what = 0, outline = 0;
      while (a.p < a.e) { uint64_t x = varint(&a), y = varint(&c); what |= wanted(&k, x, y); if (is(&k, x, "type") && is(&k, y, "multipolygon")) outline = 1; }
      if (!(what & AREA) && !(what & RAIL && outline)) continue;
      addf(&rels, "r%lld", id); tags(&rels, &k, keys, vals); add(&rels, " M", 2);
      int64_t at = 0;
      for (int start = 1; ids.p < ids.e; start = 0) {
        at += zig(varint(&ids)); uint64_t t = varint(&types), role = varint(&roles);
        if (!start) add(&rels, ",", 1);
        addf(&rels, t == 0 ? "n%lld@" : t == 1 ? "w%lld@" : "r%lld@", at); escaped(&rels, k.str[role]);
        if (t == 1 && outline) push(&members, at);
      }
      add(&rels, "\n", 1);
    }
    close_block(&k);
  }
  sortset(&members);
  Job jobs[THREADS];
  run(jobs, 1, w0, r0);
  for (int i = 0; i < THREADS; i++) { for (size_t q = 0; q < jobs[i].need.n; q++) push(&need, jobs[i].need.v[q]); free(jobs[i].need.v); }
  sortset(&need);
  lats = malloc(need.n * 4 + 4); lons = malloc(need.n * 4 + 4); if (!lats || !lons) die("memory");
  for (size_t i = 0; i < need.n; i++) lats[i] = INT32_MAX;
  fprintf(stderr, "%zu outline ways, %zu places needed\n", members.n, need.n);
  run(jobs, 2, 0, w0); save(jobs, rail, fence);
  run(jobs, 3, w0, r0); save(jobs, rail, fence);
  fwrite(rels.s, 1, rels.n, rail);
  if (fclose(rail) || fclose(fence)) die("write");
  printf("%llu\n", (unsigned long long)current);
  return 0;
}
