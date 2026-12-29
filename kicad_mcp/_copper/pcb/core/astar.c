/* The path search of the router (search.py: _run) in C. The Python function is the
   reference: same order of visits, same sums in double precision, so the same path and the same count of cells. native.py
   compiles this with the C compiler it finds; -ffp-contract=off, or a fused multiply-add would round otherwise. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct { double f, g; int64_t q; int32_t s; } entry;          /* q: a sequence number */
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
    const int32_t *price_key; const double *price; int32_t n_price;     /* what crossing one piece costs */
    double hweight; double *hc;                                         /* the estimate of the way left, one per cell, < 0 = not known yet */
    const int32_t *samples; int32_t n_samples;                          /* what fills it: x, y of target cells */
    const int32_t *wall; double wall_unit;                              /* what copper in the way costs from here on at least (route_walls), NULL = not asked */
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
    if (j->hc[i] >= 0.0 || !j->samples)
        return j->hc[i];
    int32_t y = i / j->W, x = i - y * j->W;
    double best = 1e18;
    for (int32_t k = 0; k < j->n_samples; k++) {
        double d = octile(x - j->samples[2 * k], y - j->samples[2 * k + 1], 1.4142135623730951 - 1.0);
        if (d < best) best = d;
    }
    if (best > 1e17) best = 0.0;
    return j->hc[i] = best * j->hweight;
}

/* the price of crossing a routed piece; < 0 = it can't be crossed */
static double price(const job *j, const table *t, int32_t piece)
{
    int64_t i = j->n_price ? table_find(t, piece) : -1;
    return i < 0 ? j->soft_cost : t->val[i];
}

static int32_t frontier(const heap *h, int32_t *out)                    /* the seven open states nearest to the target */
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
    j->goal = j->best = -1;
    j->touched = j->n_front = 0;
    for (int32_t k = 0; k < j->n_src && !bad; k++) {
        int32_t s = j->src[k];
        j->st[s] = j->sid; j->gs[s] = j->src_g[k]; j->par[s] = -1; j->pd[s] = 8;
        if (j->wall && j->wall[s] < 0) continue;
        bad = !push(&h, j->src_g[k] + (j->wall ? j->wall[s] * j->wall_unit : estimate(j, s % G)), j->src_g[k], ++q, s);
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
            if (j->wall && j->wall[n] < 0) continue;
            j->st[n] = j->sid; j->gs[n] = ng; j->par[n] = s; j->pd[n] = d;
            if (!push(&h, ng + (j->wall ? j->wall[n] * j->wall_unit : estimate(j, i + step)), ng, ++q, n)) { bad = 1; break; }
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
            if (j->wall && j->wall[n] < 0) continue;
            j->st[n] = j->sid; j->gs[n] = ng; j->par[n] = s; j->pd[n] = 8;
            if (!push(&h, ng + (j->wall ? j->wall[n] * j->wall_unit : hh), ng, ++q, n)) { bad = 1; break; }
        }
    }
    if (j->goal < 0 && !bad) j->n_front = frontier(&h, j->front);
    j->expanded = n_exp;
    free(h.at); free(targets.key); free(prices.key); free(prices.val);
    return bad;
}

typedef struct { int32_t *at, n, room; } list;

static int put(list *l, int32_t v)
{
    if (l->n == l->room) {
        int32_t room = l->room ? 2 * l->room : 1024, *at = realloc(l->at, room * sizeof *at);
        if (!at) return 0;
        l->at = at; l->room = room;
    }
    l->at[l->n++] = v;
    return 1;
}

/* What the way from each state to a target costs, bends left out, in units of wall_unit: a search back from the targets that ends when it meets a
   source, led by how far the sources are at least (ahead). A state it hasn't come to costs at least what the last one did with the way ahead of it,
   less its own; -1 = no way. With it the search goes straight along the best way,
   where it would else look at all that is cheaper to reach than the first copper it has to cross. */
#define DEAREST 8191                                                    /* one step counts for this many units at most */
#define RING 16383                                                      /* and with the change of what is ahead, for no more than this */
static int32_t units(double cost, double unit) { return cost >= DEAREST * unit ? DEAREST : (int32_t)(cost / unit); }

typedef struct { int32_t W, x0, y0, x1, y1, straight, slant; } aim;       /* the box round the sources, and the least a step costs */

static int32_t ahead(const aim *a, int32_t i)
{
    int32_t x = i % a->W, y = i / a->W;
    int32_t dx = x < a->x0 ? a->x0 - x : x > a->x1 ? x - a->x1 : 0, dy = y < a->y0 ? a->y0 - y : y > a->y1 ? y - a->y1 : 0;
    return dx > dy ? (dx - dy) * a->straight + dy * a->slant : (dy - dx) * a->straight + dx * a->slant;
}

/* the list a state is due in: this one at the earliest, the last one at the latest, where it is looked at again */
static int32_t slot(int32_t f, int32_t at) { return (f < at ? at : f < at + RING ? f : at + RING) & RING; }

static aim aim_of(const job *j)
{
    aim a = {j->W, INT32_MAX, INT32_MAX, -1, -1, DEAREST, DEAREST};
    for (int32_t k = 0; k < j->n_src; k++) {
        int32_t i = j->src[k] % j->G, x = i % j->W, y = i / j->W;
        if (x < a.x0) a.x0 = x;
        if (x > a.x1) a.x1 = x;
        if (y < a.y0) a.y0 = y;
        if (y > a.y1) a.y1 = y;
    }
    for (int32_t l = 0; l < j->n_layers; l++)
        for (int32_t d = 0; d < 8; d++) {
            if (!j->delta[8 * l + d]) continue;                         /* a layer the net may not use */
            int32_t u = units(j->cost[8 * l + d], j->wall_unit), *least = d % 2 ? &a.slant : &a.straight;
            if (u < *least) *least = u;
        }
    if (a.slant > 2 * a.straight) a.slant = 2 * a.straight;
    if (a.straight > a.slant) a.straight = a.slant;
    return a;
}

int route_walls(const job *j, int32_t *wall)
{
    const int32_t G = j->G, N = G * j->n_layers, net = j->net;
    const aim to = aim_of(j);
    list *due = calloc(RING + 1, sizeof *due);
    table prices = {0};
    uint8_t *done = calloc(N, 1), *goal = calloc(N, 1);
    int64_t left = 0;
    int32_t at = INT32_MAX, met = 0;
    int bad = !due || !done || !goal || (j->n_price && !table_make(&prices, j->price_key, j->price, j->n_price));
    for (int32_t s = 0; s < N; s++) wall[s] = -1;
    for (int32_t k = 0; k < j->n_src && !bad; k++) goal[j->src[k]] = 1;
    for (int32_t k = 0; k < j->n_tgt && !bad; k++)
        if (wall[j->tgt[k]] < 0) {
            int32_t f = ahead(&to, j->tgt[k] % G);
            wall[j->tgt[k]] = 0;
            if (f < at) at = f;
        }
    for (int32_t k = 0; k < j->n_tgt && !bad; k++) {
        bad = !put(&due[slot(ahead(&to, j->tgt[k] % G), at)], j->tgt[k]); left++;
    }
    for (; left && !bad; at++) {
        list *now = &due[at & RING];
        while (now->n && !bad) {
            int32_t s = now->at[--now->n], l = s / G, i = s - l * G, o = j->occ[s], f;
            double in = 0.0, more = 1.0;
            left--;
            if (done[s]) continue;                                      /* it was reached for less */
            f = wall[s] + ahead(&to, i);
            if (f > at) { bad = !put(&due[slot(f, at)], s); left++; continue; }         /* a target far behind the others */
            done[s] = 1;
            if (goal[s]) { met = 1; break; }
            if (j->cmul && (more = j->cmul[s]) < 0) continue;           /* nobody comes in here */
            if (o && o != net) {
                if (o == j->masked || (j->S[s] && j->S[s] != net) || !j->soft) continue;
                in = price(j, &prices, j->owner[s]);
                if (in < 0) continue;
            }
            double here = in + (j->hist ? j->hist[s] : 0.0);
            for (int32_t d = 0; d < 8 && !bad; d++) {
                int32_t n = s - j->delta[8 * l + d], w;
                if (n == s || done[n]) continue;
                w = wall[s] + units(j->cost[8 * l + d] * more + here, j->wall_unit);
                if (wall[n] >= 0 && wall[n] <= w) continue;
                wall[n] = w; bad = !put(&due[slot(w + ahead(&to, n % G), at)], n); left++;
            }
            if (!j->vias) continue;
            o = j->vocc[i];
            if (o && o != net) {
                if ((j->SV[i] && j->SV[i] != net) || !j->soft) continue;
                double p = price(j, &prices, j->vowner[i]);
                if (p < 0) continue;
                if (p > in) in = p;
            }
            int32_t w = wall[s] + units(j->via_cost + in, j->wall_unit);
            f = w + ahead(&to, i);
            for (int32_t k = 0; k < j->n_ok && !bad; k++) {
                int32_t n = j->layers_ok[k] * G + i;
                if (n == s || done[n] || (wall[n] >= 0 && wall[n] <= w)) continue;
                wall[n] = w; bad = !put(&due[slot(f, at)], n); left++;
            }
        }
        if (met) break;
    }
    for (int32_t s = 0; s < N && met; s++)
        if (!done[s]) {
            int32_t f = at - ahead(&to, s % G);
            wall[s] = f > 0 ? f : 0;
        }
    for (int k = 0; due && k <= RING; k++) free(due[k].at);
    free(due); free(done); free(goal); free(prices.key); free(prices.val);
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

/* ---- all routed copper near a search's window, drawn into its maps in one go: what window.py's loops over Oracle.near do piece by
   piece, with the gaps of Oracle._need for routed copper. */
typedef struct {
    int32_t n; const int32_t *id, *net, *layer;                         /* one per piece; layer -1 = a via, on all of them */
    const double *shape;                                                /* 9 per piece: the box (geom.py), its clearance, its hole's radius */
    int32_t nid, ally, partner, raised;                                 /* the window's net, and the nets it may come close to */
    double clr, partner_gap, hole_clr, hole_to_hole;
    double x0, y0, step; int32_t W, H;
    int32_t n_layers; const int32_t *layers; int32_t all_layers;
    double hw, tol, guard, vr, vdrill; int32_t vias, soft;
    int32_t *occ, *owner, *vocc, *vowner;
    int32_t *rows;                                                      /* room for 3 * H */
    const int32_t *cells; int32_t n_cells, via_cells;                   /* route_on: these cells, sorted, tracks or via sites */
    int32_t *out; int32_t room;
} copper;

typedef struct { int32_t id, at; } piece;

static int by_id(const void *a, const void *b)
{
    const piece *p = a, *q = b;
    return p->id < q->id ? -1 : p->id > q->id;
}

/* the rows of cells one piece's copper (hole = 0) or hole closes for a track (via = 0) or a via; 0 = none */
static int32_t closed(const copper *c, int32_t k, int hole, int via)
{
    const double *g = c->shape + 9 * k, half = via ? c->vr : c->hw;
    const int own = c->nid && c->net[k] == c->nid, allied = c->ally && c->net[k] == c->ally;
    double need;
    if (hole) {
        int any = 0;
        need = 0;
        if (!own && !allied) { need = c->hole_clr > 0 ? c->hole_clr : 0.0; any = 1; }
        if (via && c->hole_to_hole > 0) {
            double h = c->hole_to_hole + c->vdrill / 2 - half;
            if (!any || h > need) need = h;
            any = 1;
        }
        if (!any) return 0;
    } else {
        if (own || allied) return 0;
        need = c->clr > g[7] ? c->clr : g[7];
        if (c->partner && !c->raised && c->net[k] == c->partner && c->partner_gap < need) need = c->partner_gap;
        if (via) {
            double h = c->hole_clr + c->vdrill / 2 - half;
            if (h > need) need = h;
        }
    }
    const int track = c->layer[k] >= 0;                                 /* beside a track's straight side a step between two free cells is legal all along: with a
                                                                           margin for corners, tracks kept a whole cell more apart than they have to */
    double grow = need + half - c->tol, extra = track && !via ? 0.0 : c->guard;
    if (!via && !track) {
        double reach = half + need, sag = sqrt(reach * reach + c->step * c->step / 2.0) - reach;
        if (sag > extra) extra = sag;
    }
    grow += extra;
    double R = (hole ? g[8] : g[6]) + grow;
    if (R <= 0) return 0;
    double ux = hole ? 1.0 : g[2], uy = hole ? 0.0 : g[3], half_len = hole ? 0.0 : g[4], s = c->step;
    double ax = (g[0] - ux * half_len - c->x0) / s, ay = (g[1] - uy * half_len - c->y0) / s;
    double bx = (g[0] + ux * half_len - c->x0) / s, by = (g[1] + uy * half_len - c->y0) / s;
    R /= s;
    if ((ax < bx ? ax : bx) - R > c->W || (ax < bx ? bx : ax) + R < 0 || (ay < by ? ay : by) - R > c->H || (ay < by ? by : ay) + R < 0)
        return 0;
    return route_capsule(ax, ay, bx, by, R, hypot(bx - ax, by - ay), c->W, c->H, c->rows);
}

static piece *in_order(const copper *c)
{
    piece *p = malloc((c->n + 1) * sizeof *p);
    int sorted = 1;
    if (!p) return NULL;
    for (int32_t k = 0; k < c->n; k++) {
        p[k].id = c->id[k]; p[k].at = k;
        if (k && p[k].id < p[k - 1].id) sorted = 0;
    }
    if (!sorted) qsort(p, c->n, sizeof *p, by_id);
    return p;
}

/* how many shapes were drawn, -1 = out of memory */
int32_t route_draw(const copper *c)
{
    const int32_t G = c->W * c->H;
    int32_t drawn = 0;
    piece *p = in_order(c);
    if (!p) return -1;
    for (int32_t li = 0; li < c->n_layers + c->all_layers; li++) {      /* the tracks' maps, then the vias', layer after layer */
        int via = li >= c->n_layers;
        int32_t l = via ? li - c->n_layers : c->layers[li];
        if (via && !c->vias) break;
        int32_t *map = via ? c->vocc : c->occ, *own = via ? c->vowner : c->owner, base = via ? 0 : li * G;
        for (int32_t k = 0; k < c->n; k++) {
            int32_t at = p[k].at, on = c->layer[at];
            if (on != l && !(on < 0 && (!via || l == 0))) continue;
            for (int hole = 0; hole <= (on < 0); hole++) {
                int32_t n = closed(c, at, hole, via);
                if (!n) continue;
                drawn++;
                if (c->soft) route_share(map, own, base, c->W, c->rows, n, p[k].id);
                else route_mark(map, own, base, c->W, c->rows, n, -1, p[k].id);
            }
        }
    }
    free(p);
    return drawn;
}

/* a price on the cells that lie nearer to routed copper than each of n gaps, a layer's own n; the prices of the gaps a cell is in add up */
int route_near(copper *c, const double *gap, const float *price, int32_t n, float *out)
{
    const int32_t G = c->W * c->H;
    uint8_t *in = malloc(G);
    if (!in) return 1;
    for (int32_t g = 0; g < n * c->n_layers; g++) {
        const int32_t li = g / n;
        memset(in, 0, G);
        c->clr = gap[g];
        for (int32_t k = 0; k < c->n; k++) {
            if (c->layer[k] >= 0 && c->layer[k] != c->layers[li]) continue;
            int32_t m = closed(c, k, 0, 0);
            for (int32_t r = 0; r < m; r++)
                memset(in + c->rows[3 * r] * c->W + c->rows[3 * r + 1], 1, c->rows[3 * r + 2] - c->rows[3 * r + 1] + 1);
        }
        for (int32_t i = 0; i < G; i++) if (in[i]) out[li * G + i] += price[g];
    }
    free(in);
    return 0;
}

/* which pieces stand on each of the given cells: pairs of cell and piece in out. How many pairs there are (only the first room of them are written) */
int32_t route_on(const copper *c)
{
    const int32_t G = c->W * c->H;
    int32_t found = 0;
    for (int32_t li = 0; li < (c->via_cells ? 1 : c->n_layers); li++)
        for (int32_t k = 0; k < c->n; k++) {
            if (!c->via_cells && c->layer[k] >= 0 && c->layer[k] != c->layers[li]) continue;
            for (int hole = 0; hole <= (c->layer[k] < 0); hole++) {
                int32_t n = closed(c, k, hole, c->via_cells), i = 0;
                for (int32_t r = 0; r < n; r++) {
                    int32_t a = li * G + c->rows[3 * r] * c->W, lo = 0, hi = c->n_cells;
                    while (lo < hi) { int32_t m = (lo + hi) / 2; if (c->cells[m] < a + c->rows[3 * r + 1]) lo = m + 1; else hi = m; }
                    for (i = lo; i < c->n_cells && c->cells[i] <= a + c->rows[3 * r + 2]; i++) {
                        if (found < c->room) { c->out[2 * found] = c->cells[i]; c->out[2 * found + 1] = c->id[k]; }
                        found++;
                    }
                }
            }
        }
    return found;
}

/* a price on the cells within reach of each point: x, y, reach (mm), cost per cell, layer (index in the window, -1 = every one) */
int route_heat(const double *points, int32_t n, double x0, double y0, double step, int32_t W, int32_t H, int32_t n_layers, float *out)
{
    int32_t *rows = malloc(3 * (size_t)H * sizeof *rows);
    if (!rows) return 1;
    for (int32_t k = 0; k < n; k++) {
        const double *p = points + 5 * k;
        double x = (p[0] - x0) / step, y = (p[1] - y0) / step, R = p[2] / step;
        int32_t only = (int32_t)p[4], m = R > 0 ? route_capsule(x, y, x, y, R, 0.0, W, H, rows) : 0;
        for (int32_t l = 0; l < n_layers; l++)
            for (int32_t r = 0; r < m && (only < 0 || only == l); r++)
                for (int32_t i = l * W * H + rows[3 * r] * W + rows[3 * r + 1], e = l * W * H + rows[3 * r] * W + rows[3 * r + 2]; i <= e; i++)
                    out[i] = (float)(out[i] + p[3]);
    }
    free(rows);
    return 0;
}

/* what a cell costs inside soft shapes (a supply via's spokes, a place kept free) of other nets: the dearest price that covers it. shape: 8 per piece,
   the box (geom.py; straight ones only) and the price; layer -1 = every one. A cell with a price below 0 stays closed. */
int route_prices(const int32_t *net, const int32_t *layer, const double *shape, int32_t n, int32_t nid, double x0, double y0, double step, int32_t W, int32_t H,
                 const int32_t *layers, int32_t n_layers, double grow, float *out)
{
    int32_t *rows = malloc(3 * (size_t)H * sizeof *rows);
    if (!rows) return 1;
    for (int32_t k = 0; k < n; k++) {
        const double *g = shape + 8 * k, R = g[6] + grow, reach = g[4] + g[5] + fabs(R);
        int32_t m;
        if (nid && net[k] == nid) continue;
        if (g[0] + reach < x0 || g[0] - reach > x0 + W * step || g[1] + reach < y0 || g[1] - reach > y0 + H * step) continue;
        if (R > 0 && (g[5] == 0 || g[4] == 0)) {
            double dx = g[5] == 0 ? g[2] * g[4] : -g[3] * g[5], dy = g[5] == 0 ? g[3] * g[4] : g[2] * g[5];
            double ax = (g[0] - dx - x0) / step, ay = (g[1] - dy - y0) / step, bx = (g[0] + dx - x0) / step, by = (g[1] + dy - y0) / step;
            m = route_capsule(ax, ay, bx, by, R / step, hypot(bx - ax, by - ay), W, H, rows);
        } else {
            double ex = fabs(g[2]) > 0.5 ? g[4] : g[5], ey = fabs(g[2]) > 0.5 ? g[5] : g[4], r = R;
            if (r < 0) { ex += r; ey += r; r = 0; if (ex < 0 || ey < 0) continue; }
            m = route_box((g[0] - x0) / step, (g[1] - y0) / step, ex / step, ey / step, r / step, W, H, rows);
        }
        for (int32_t l = 0; l < n_layers; l++) {
            if (layer[k] >= 0 && layer[k] != layers[l]) continue;
            for (int32_t r = 0; r < m; r++)
                for (int32_t i = l * W * H + rows[3 * r] * W + rows[3 * r + 1], e = l * W * H + rows[3 * r] * W + rows[3 * r + 2]; i <= e; i++)
                    if (out[i] >= 0 && out[i] < g[7]) out[i] = (float)g[7];
        }
    }
    free(rows);
    return 0;
}
