/* The two path searches of the router (guided/astar.py: search, v2/search.py: _run) in C. The Python functions are the
   reference: same order of visits, same sums in double precision, so the same path and the same count of cells. native.py
   compiles this with the C compiler it finds; -ffp-contract=off, or a fused multiply-add would round otherwise. */
#include <stdint.h>
#include <stdlib.h>

typedef struct { double f, g; int64_t q; int32_t s; } entry;          /* q: a sequence number (v2), or 0 (v1) */
typedef struct { entry *at; int64_t n, room; } heap;

static int before(const entry *a, const entry *b)
{
    if (a->f != b->f) return a->f < b->f;
    if (a->g != b->g) return a->g < b->g;
    if (a->q != b->q) return a->q < b->q;
    return a->s < b->s;
}

static int push(heap *h, double f, double g, int64_t q, int32_t s)
{
    if (h->n == h->room) {
        int64_t room = h->room ? 2 * h->room : 4096;
        entry *at = realloc(h->at, room * sizeof *at);
        if (!at) return 0;
        h->at = at; h->room = room;
    }
    entry e = {f, g, q, s};
    int64_t i = h->n++;
    while (i && before(&e, &h->at[(i - 1) / 2])) { h->at[i] = h->at[(i - 1) / 2]; i = (i - 1) / 2; }
    h->at[i] = e;
    return 1;
}

static entry pop(heap *h)
{
    entry top = h->at[0], e = h->at[--h->n];
    int64_t i = 0, k;
    while ((k = 2 * i + 1) < h->n) {
        if (k + 1 < h->n && before(&h->at[k + 1], &h->at[k])) k++;
        if (!before(&h->at[k], &e)) break;
        h->at[i] = h->at[k]; i = k;
    }
    h->at[i] = e;
    return top;
}

/* a set of numbers, or a map from them to a cost: open addressing, -1 = free */
typedef struct { int32_t *key; double *val; uint32_t mask; } table;

static int table_make(table *t, const int32_t *key, const double *val, int32_t n)
{
    uint32_t size = 16;
    while (size < 2u * (uint32_t)n) size *= 2;
    t->mask = size - 1;
    t->key = malloc(size * sizeof *t->key);
    t->val = val ? malloc(size * sizeof *t->val) : NULL;
    if (!t->key || (val && !t->val)) return 0;
    for (uint32_t i = 0; i < size; i++) t->key[i] = -1;
    for (int32_t k = 0; k < n; k++) {
        uint32_t i = (uint32_t)key[k] * 2654435769u & t->mask;
        while (t->key[i] != -1 && t->key[i] != key[k]) i = (i + 1) & t->mask;
        t->key[i] = key[k];
        if (val) t->val[i] = val[k];
    }
    return 1;
}

static int64_t table_find(const table *t, int32_t key)
{
    uint32_t i = (uint32_t)key * 2654435769u & t->mask;
    while (t->key[i] != -1) {
        if (t->key[i] == key) return i;
        i = (i + 1) & t->mask;
    }
    return -1;
}

typedef struct {
    int32_t G, W, net, n_layers, n_ok, n_src, n_tgt;
    uint32_t sid;
    double *gs; uint32_t *st; int32_t *par; uint8_t *pd;               /* the grid's scratch, one per state */
    const int32_t *occ, *vocc, *S, *SV, *owner, *vowner;
    const float *cmul, *hist;                                           /* NULL = none */
    const int32_t *src; const double *src_g;
    const int32_t *tgt;
    const double *turn;                                                 /* 9 x 8 */
    const int32_t *delta; const double *cost;                           /* 8 for each layer */
    const int32_t *layers_ok;
    int32_t vias, soft, masked;
    double via_cost, soft_cost;                                         /* soft_cost < 0: a piece with no price stays hard */
    const int32_t *price_key; const double *price; int32_t n_price;     /* v2: what crossing one piece costs */
    double hweight; int32_t tx, ty;                                     /* v1's estimate: octile to one cell */
    double *hc;                                                         /* v2's estimate, one per cell, < 0 = not known yet */
    const int32_t *samples; int32_t n_samples;                          /* what fills it: x, y of target cells */
    const int32_t *col, *row; const double *tile; int32_t n_col;        /* and the way there by tiles, NULL = none */
    double slack, pitch;
    int64_t cap;
    /* answers */
    int64_t expanded; int32_t goal, best, touched, n_front; int32_t front[8];
} job;

static double octile(int32_t ax, int32_t ay, double k)
{
    if (ax < 0) ax = -ax;
    if (ay < 0) ay = -ay;
    return ax > ay ? ax + k * ay : ay + k * ax;
}

static double estimate(job *j, int32_t i)
{
    if (!j->hc)
        return octile(i % j->W - j->tx, i / j->W - j->ty, 0.41421356) * j->hweight;
    if (j->hc[i] >= 0.0 || !j->samples)
        return j->hc[i];
    int32_t y = i / j->W, x = i - y * j->W;
    double best = 1e18;
    for (int32_t k = 0; k < j->n_samples; k++) {
        double d = octile(x - j->samples[2 * k], y - j->samples[2 * k + 1], 1.4142135623730951 - 1.0);
        if (d < best) best = d;
    }
    if (best > 1e17) best = 0.0;
    if (j->tile) {
        double td = j->tile[j->row[y] * j->n_col + j->col[x]];
        if (td >= 0.0) {
            td = (td - j->slack) / j->pitch;
            if (td > best) best = td;
        }
    }
    return j->hc[i] = best * j->hweight;
}

/* the price of crossing a routed piece; < 0 = it can't be crossed */
static double price(const job *j, const table *t, int32_t piece)
{
    int64_t i = j->n_price ? table_find(t, piece) : -1;
    return i < 0 ? j->soft_cost : t->val[i];
}

static int32_t frontier(const heap *h, int32_t *out)                    /* v2: the seven open states nearest to the target */
{
    entry near[7];
    int32_t n = 0;
    for (int64_t k = 0; k < h->n; k++) {
        entry e = h->at[k];
        e.f -= e.g; e.g = 0;
        if (n == 7 && !before(&e, &near[6])) continue;
        int32_t i = n < 7 ? n++ : 6;
        while (i && before(&e, &near[i - 1])) { near[i] = near[i - 1]; i--; }
        near[i] = e;
    }
    for (int32_t k = 0; k < n; k++) out[k] = near[k].s;
    return n;
}

/* 0 = done, 1 = out of memory */
int route_search(job *j)
{
    const int32_t G = j->G, net = j->net;
    heap h = {0};
    table targets = {0}, prices = {0};
    int64_t q = 0, n_exp = 0;
    double best_h = 1e18;
    int bad = !table_make(&targets, j->tgt, NULL, j->n_tgt) || (j->n_price && !table_make(&prices, j->price_key, j->price, j->n_price));
    const int v2 = j->hc != NULL;
    j->goal = j->best = -1;
    j->touched = j->n_front = 0;
    for (int32_t k = 0; k < j->n_src && !bad; k++) {
        int32_t s = j->src[k];
        j->st[s] = j->sid; j->gs[s] = j->src_g[k]; j->par[s] = -1; j->pd[s] = 8;
        bad = !push(&h, j->src_g[k] + estimate(j, s % G), j->src_g[k], v2 ? ++q : 0, s);
    }
    while (h.n && !bad) {
        entry e = pop(&h);
        int32_t s = e.s;
        if (e.g > j->gs[s]) continue;
        if (table_find(&targets, s) >= 0) { j->goal = s; break; }
        if (++n_exp > j->cap) break;
        int32_t l = s / G, i = s - l * G;
        double hh = e.f - e.g;
        if (hh < best_h) { best_h = hh; j->best = s; }
        const double *tc = j->turn + 8 * j->pd[s];
        for (int d = 0; d < 8; d++) {
            int32_t step = j->delta[8 * l + d], n = s + step, o = j->occ[n];
            double c = j->cost[8 * l + d], extra = 0.0;
            if (o && o != net) {
                if (o == j->masked) { j->touched = 1; continue; }
                if (!j->soft) continue;
                o = j->S[n];
                if (o && o != net) {
                    if (o == j->masked) j->touched = 1;
                    continue;
                }
                extra = j->owner ? price(j, &prices, j->owner[n]) : j->soft_cost;
                if (extra < 0) continue;
            }
            if (j->cmul) {
                double m = j->cmul[n];
                if (m < 0) continue;
                c = c * m;
            }
            double ng = e.g + c + tc[d] + extra;
            if (j->hist) ng += j->hist[n];
            if (j->st[n] == j->sid && j->gs[n] <= ng) continue;
            j->st[n] = j->sid; j->gs[n] = ng; j->par[n] = s; j->pd[n] = d;
            if (!push(&h, ng + estimate(j, i + step), ng, v2 ? ++q : 0, n)) { bad = 1; break; }
        }
        if (!j->vias || bad) continue;
        int32_t o = j->vocc[i];
        double extra = 0.0;
        if (o && o != net) {
            if (!j->soft) continue;
            o = j->SV[i];
            if (o && o != net) continue;
            extra = j->vowner ? price(j, &prices, j->vowner[i]) : j->soft_cost;
            if (extra < 0) continue;
        }
        for (int32_t k = 0; k < j->n_ok; k++) {
            int32_t l2 = j->layers_ok[k], n = l2 * G + i;
            double e2 = extra;
            if (l2 == l) continue;
            o = j->occ[n];
            if (o && o != net) {
                if (!j->soft) continue;
                o = j->S[n];
                if (o && o != net) continue;
                double x = j->owner ? price(j, &prices, j->owner[n]) : j->soft_cost;
                if (x < 0) continue;
                if (!j->owner || x > e2) e2 = x;
            }
            if (j->cmul && j->cmul[n] < 0) continue;
            double ng = e.g + j->via_cost + e2;
            if (j->st[n] == j->sid && j->gs[n] <= ng) continue;
            j->st[n] = j->sid; j->gs[n] = ng; j->par[n] = s; j->pd[n] = 8;
            if (!push(&h, ng + hh, ng, v2 ? ++q : 0, n)) { bad = 1; break; }
        }
    }
    if (v2 && j->goal < 0 && !bad) j->n_front = frontier(&h, j->front);
    j->expanded = n_exp;
    free(h.at); free(targets.key); free(prices.key); free(prices.val);
    return bad;
}

/* ---- rows of cells under a shape, as grid.py's capsule_spans and box_spans give them, and their marks in a window. A row is
   three numbers: y, first x, last x. */
#include <math.h>

static int32_t up(double v) { return (int32_t)ceil(v - 1e-9); }
static int32_t down(double v) { return (int32_t)floor(v + 1e-9); }

static int32_t row(int32_t *out, int32_t n, int32_t W, int32_t y, double lo, double hi)
{
    int32_t i0 = up(lo), i1 = down(hi);
    if (i0 < 1) i0 = 1;
    if (i1 > W - 2) i1 = W - 2;
    if (i0 > i1) return n;
    out[3 * n] = y; out[3 * n + 1] = i0; out[3 * n + 2] = i1;
    return n + 1;
}

/* everything in cells; L: the length, as Python's hypot has it */
int32_t route_capsule(double ax, double ay, double bx, double by, double R, double L, int32_t W, int32_t H, int32_t *out)
{
    double dx = bx - ax, dy = by - ay, R2 = R * R, low = ay <= by ? ay : by, high = ay <= by ? by : ay;
    int32_t r0 = up(low - R), r1 = down(high + R), n = 0, ne = 0;
    double edge[4][4];
    if (r0 < 1) r0 = 1;
    if (r1 > H - 2) r1 = H - 2;
    if (L >= 1e-9) {
        double nx = -dy / L * R, ny = dx / L * R;
        double quad[4][2] = {{ax + nx, ay + ny}, {bx + nx, by + ny}, {bx - nx, by - ny}, {ax - nx, ay - ny}};
        for (int k = 0; k < 4; k++) {
            double *p = quad[k], *q = quad[(k + 1) % 4];
            if (fabs(p[1] - q[1]) <= 1e-12) continue;
            if (!(p[1] < q[1])) { double *t = p; p = q; q = t; }
            edge[ne][0] = p[0]; edge[ne][1] = p[1]; edge[ne][2] = q[0]; edge[ne++][3] = q[1];
        }
    }
    for (int32_t y = r0; y <= r1; y++) {
        double lo = 1e18, hi = -1e18, d = y - ay, q = R2 - d * d;
        if (q >= 0) { q = sqrt(q); lo = ax - q; hi = ax + q; }
        if (L < 1e-9) {
            if (hi >= lo) n = row(out, n, W, y, lo, hi);
            continue;
        }
        d = y - by; q = R2 - d * d;
        if (q >= 0) {
            q = sqrt(q);
            if (bx - q < lo) lo = bx - q;
            if (bx + q > hi) hi = bx + q;
        }
        for (int k = 0; k < ne; k++) {
            double *e = edge[k];
            if (e[1] <= y && y <= e[3]) {
                double x = e[0] + (y - e[1]) * (e[2] - e[0]) / (e[3] - e[1]);
                if (x < lo) lo = x;
                if (x > hi) hi = x;
            }
        }
        if (lo < 1e17) n = row(out, n, W, y, lo, hi);
    }
    return n;
}

int32_t route_box(double x, double y, double ex, double ey, double r, int32_t W, int32_t H, int32_t *out)
{
    int32_t r0 = up(y - ey - r), r1 = down(y + ey + r), n = 0;
    if (r0 < 1) r0 = 1;
    if (r1 > H - 2) r1 = H - 2;
    for (int32_t iy = r0; iy <= r1; iy++) {
        double d = fabs(iy - y) - ey, half = ex + r;
        if (d > 0) {
            double q = r * r - d * d;
            if (q < 0) continue;
            half = ex + sqrt(q);
        }
        n = row(out, n, W, iy, x - half, x + half);
    }
    return n;
}

void route_mark(int32_t *map, int32_t *owner, int32_t base, int32_t W, const int32_t *rows, int32_t n, int32_t value, int32_t piece)
{
    for (int32_t k = 0; k < n; k++)
        for (int32_t i = base + rows[3 * k] * W + rows[3 * k + 1], e = base + rows[3 * k] * W + rows[3 * k + 2]; i <= e; i++) {
            map[i] = value;
            if (owner) owner[i] = piece;
        }
}

/* The same for a map in which copper may be crossed: a cell keeps the first piece that stands on it. */
void route_share(int32_t *map, int32_t *owner, int32_t base, int32_t W, const int32_t *rows, int32_t n, int32_t piece)
{
    for (int32_t k = 0; k < n; k++)
        for (int32_t i = base + rows[3 * k] * W + rows[3 * k + 1], e = base + rows[3 * k] * W + rows[3 * k + 2]; i <= e; i++) {
            map[i] = -1;
            if (!owner[i]) owner[i] = piece;
        }
}
