// The solver a baked circuit runs in: small blocks, each with its own time steps, its equations sorted ahead of time
// (kicad_mcp/bake writes the arrays), so that a step is a fixed list of multiplications and additions.
//
// This file is the only source. Renode compiles it as it is; kicad_mcp/bake/to_js.py turns it into BakedCircuit.mjs for the
// JavaScript simulators, which is why it keeps to a small part of C#: `this.` before every member, one declaration a line, no
// integer division, casts written (int)(x), arrays of double and int only, Math.Sqrt, Exp, Log, Abs, Min, Max, Floor.
//
// A block's equations: C x' + F(x, p, u) = 0. x: node voltages and branch currents. p: ports, what other blocks set (linear in
// time over an advance). u: inputs, which step (a level, a PWM's edge). Integrated by Rodas3 (Sandu et al. 1997: L-stable,
// order 3 with an order 2 estimate, one factorisation a step). A PWM whose periods change little is leapt over: the last
// simulated period stands for the next ones, shifted by what each of them adds.
using System;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BakedBlock
    {
        // structure and values, set by the loader
        public int n;
        public int np;
        public int nu;
        public int nz;              // entries of the matrix, with the ones elimination fills in
        public int[] inputs;        // u -> the model's input
        public int[] cPos;          // C's entries: place in the matrix, row, column
        public int[] cRow;
        public int[] cCol;
        public double[] cVal;
        public int[] cpRow;         // and those of C on ports
        public int[] cpCol;
        public double[] cpVal;
        public int[] gRow;          // linear terms: row, variable (x, then p, then u), place in the matrix or -1
        public int[] gVar;
        public int[] gPos;
        public double[] gVal;
        public double[] k0;         // constant terms
        public int[] eFrom;         // elements: a tape of operations each; first, end
        public int[] eTo;
        public int[] eLinear;       // 1: linear in x and p for given inputs, worked out only when an input steps
        public int[] eRow1;         // the rows it adds to (+) and takes from (-), or -1
        public int[] eRow2;
        public int[] op;            // the tapes: operation, its two arguments (places in the tape), a constant
        public int[] oa;
        public int[] ob;
        public double[] ok;
        public int[] pos1;          // for a variable: where d(element) / d(variable) goes for each row, or -1
        public int[] pos2;
        public int[] lu;            // the elimination, see Factor()
        public int[] solve;
        public int[] rowAt;         // k-th pivot's row and column
        public int[] colAt;
        public double[] atol;       // what counts as an error of one, per unknown, and its share of the value
        public double rtol;
        public int[] seen;          // 1: someone reads it from outside
        public double slowest;      // the longest time constant of all it stores
        public double[] mem;        // how long each unknown remembers, seconds: what forgets within a period is set anew in each
        // state
        public double t;
        public double[] x;
        public double[] p;
        public double[] dp;         // slope of the ports
        public double[] u;
        public double h;
        public bool asleep;
        public bool failed;
        public int steps;
        public int refused;
        public int evals;
        // work
        public double[] a;          // the matrix
        public double[] jl;         // its part that only changes with an input
        public double[] jf;         // dF/dx where it was last worked out
        public double[] fl;         // F's linear terms on u, and the constants
        public double[] f;
        public double[] ft;
        public double[] val;
        public double[] adj;
        public double[] vold;       // diodes: the voltage of the last iteration
        public double[] k1;
        public double[] k3;
        public double[] k4;
        public double[] k2;
        public double[] y;
        public double[] r;
        public double[] w;
        public double[] xn;
        public double[] lp;         // linear terms on ports and element slopes on them, n x np
        public double[] lpl;
        public bool limited;
        public double worst;
        // results since they were last taken
        public double[] lo;
        public double[] hi;
        public double[] area;
        public double tArea;
        // PWM leaps
        public double period;       // of the PWMs in this block, 0: none, or they don't share one
        public double pStart;       // a period's start
        public double[] orbitT;
        public double[] orbitX;
        public int orbitN;
        public bool orbitOn;
        public double[] xs;         // x at the period's start
        public double[] d1;
        public double[] meanWas;
        public double[] stepWas;
        public double[] d2;
        public int dSeen;
        public bool leaping;
        public double leapAt;
        public double leapM;
        public double leapMax;
        public double leapErr;
        public int leaps;
        public double[] predicted;
        public bool checkLeap;
        public double[] meanOf;     // over the last advance
        public double[] areaWas;
        public double lastStep;
        public bool squared;        // that step went by Newton: what jumped did so at its start
        public bool takenAll;
        public double work;         // operations done, 5 to 20 ns each
        public double floor;        // the shortest step: what is over sooner is not followed, only its end (set by the loader)
        public bool jump;           // an input stepped: the next step starts with Newton

        public void Prepare()
        {
            this.x = new double[this.n];
            this.p = new double[this.np];
            this.dp = new double[this.np];
            this.u = new double[this.nu];
            this.a = new double[this.nz];
            this.jl = new double[this.nz];
            this.jf = new double[this.nz];
            this.fl = new double[this.n];
            this.f = new double[this.n];
            this.ft = new double[this.n];
            this.val = new double[this.op.Length];
            this.adj = new double[this.op.Length];
            this.vold = new double[this.op.Length];
            this.k1 = new double[this.n];
            this.k2 = new double[this.n];
            this.k3 = new double[this.n];
            this.k4 = new double[this.n];
            this.y = new double[this.n];
            this.r = new double[this.n];
            this.w = new double[this.n];
            this.xn = new double[this.n];
            this.lp = new double[this.n * this.np];
            this.lpl = new double[this.n * this.np];
            this.lo = new double[this.n];
            this.hi = new double[this.n];
            this.area = new double[this.n];
            this.orbitT = new double[600];
            this.orbitX = new double[600 * this.n];
            this.xs = new double[this.n];
            this.d1 = new double[this.n];
            this.meanWas = new double[this.n];
            this.stepWas = new double[this.n];
            this.d2 = new double[this.n];
            this.predicted = new double[this.n];
            this.meanOf = new double[this.n];
            this.areaWas = new double[this.n];
            this.lastStep = 1e-9;
            this.t = 0;
            this.h = 1e-9;
            this.jump = false;
            this.asleep = false;
            this.failed = false;
            this.steps = 0;
            this.refused = 0;
            this.evals = 0;
            this.period = 0;
            this.pStart = 0;
            this.orbitN = 0;
            this.orbitOn = false;
            this.dSeen = 0;
            this.leaping = false;
            this.leapAt = 0;
            this.leapM = 0;
            this.leapMax = 4;
            this.leapErr = 0;
            this.leaps = 0;
            this.checkLeap = false;
            this.limited = false;
            this.worst = 0;
            this.tArea = 0;
            this.ResetStats();
        }

        // -- the equations
        // One element's tape: its value, then backwards its slopes on the variables. Returns the value.
        public double Tape(int e, bool slopes, bool limit)
        {
            int[] _eFrom = this.eFrom;
            int[] _eTo = this.eTo;
            int[] _eRow1 = this.eRow1;
            int[] _eRow2 = this.eRow2;
            int[] _op = this.op;
            int[] _oa = this.oa;
            int[] _ob = this.ob;
            double[] _ok = this.ok;
            int[] _pos1 = this.pos1;
            int[] _pos2 = this.pos2;
            double[] _p = this.p;
            double[] _u = this.u;
            double[] _y = this.y;
            int from = _eFrom[e];
            int to = _eTo[e];
            double[] v = this.val;
            for(int i = from; i < to; i++)
            {
                int o = _op[i];
                if(o == 1)
                {
                    int k = _oa[i];
                    v[i] = k < this.n ? _y[k] : k < this.n + this.np ? _p[k - this.n] : _u[k - this.n - this.np];
                }
                else if(o == 0) v[i] = _ok[i];
                else if(o == 2) v[i] = v[_oa[i]] + v[_ob[i]];
                else if(o == 3) v[i] = v[_oa[i]] - v[_ob[i]];
                else if(o == 4) v[i] = v[_oa[i]] * v[_ob[i]];
                else if(o == 5) v[i] = v[_oa[i]] / v[_ob[i]];
                else if(o == 6) v[i] = Math.Sqrt(Math.Max(v[_oa[i]], 0.0));
                else if(o == 7) v[i] = this.Diode(i, v[_oa[i]], limit);
                else if(o == 8) v[i] = this.Mos(i, v[_oa[i]], v[_ob[i]]);
                else if(o == 10) v[i] = Math.Exp(Math.Min(v[_oa[i]], 80.0));
                else if(o == 11) v[i] = Math.Log(Math.Max(v[_oa[i]], 1e-300));
                else if(o == 12) v[i] = Math.Abs(v[_oa[i]]);
                else if(o == 13) v[i] = Math.Min(v[_oa[i]], v[_ob[i]]);
                else if(o == 14) v[i] = Math.Max(v[_oa[i]], v[_ob[i]]);
                // 9: room for a slope and a constant of the operation before it, which has filled it
            }
            int last = to - 1;
            while(_op[last] == 9) last--;
            double result = v[last];
            if(!slopes) return result;
            double[] d = this.adj;
            for(int i = from; i < to; i++) d[i] = 0;
            d[last] = 1;
            int r1 = _eRow1[e];
            int r2 = _eRow2[e];
            double[] m = this.jf;
            double[] q = this.lp;
            for(int i = last; i >= from; i--)
            {
                double g = d[i];
                if(g == 0) continue;
                int o = _op[i];
                if(o == 1)
                {
                    int k = _oa[i];
                    if(k < this.n)
                    {
                        if(_pos1[i] >= 0) m[_pos1[i]] += g;
                        if(_pos2[i] >= 0) m[_pos2[i]] -= g;
                    }
                    else if(k < this.n + this.np)
                    {
                        if(r1 >= 0) q[r1 * this.np + k - this.n] += g;
                        if(r2 >= 0) q[r2 * this.np + k - this.n] -= g;
                    }
                }
                else if(o == 2)
                {
                    d[_oa[i]] += g;
                    d[_ob[i]] += g;
                }
                else if(o == 3)
                {
                    d[_oa[i]] += g;
                    d[_ob[i]] -= g;
                }
                else if(o == 4)
                {
                    d[_oa[i]] += g * v[_ob[i]];
                    d[_ob[i]] += g * v[_oa[i]];
                }
                else if(o == 5)
                {
                    d[_oa[i]] += g / v[_ob[i]];
                    d[_ob[i]] -= g * v[i] / v[_ob[i]];
                }
                else if(o == 6) d[_oa[i]] += v[i] > 0 ? g / (2 * v[i]) : 0;
                else if(o == 7) d[_oa[i]] += g * v[i + 1];
                else if(o == 8)
                {
                    d[_oa[i]] += g * v[i + 1];
                    d[_ob[i]] += g * v[i + 2];
                }
                else if(o == 10) d[_oa[i]] += g * v[i];
                else if(o == 11) d[_oa[i]] += g / Math.Max(v[_oa[i]], 1e-300);
                else if(o == 12) d[_oa[i]] += v[_oa[i]] < 0 ? -g : g;
                else if(o == 13) d[v[_oa[i]] <= v[_ob[i]] ? _oa[i] : _ob[i]] += g;
                else if(o == 14) d[v[_oa[i]] >= v[_ob[i]] ? _oa[i] : _ob[i]] += g;
            }
            return result;
        }

        // SPICE's diode, with a constant for its breakdown. Its constants: is, n Vt, breakdown volts (0: none), its current
        // (behind the operation, in the room its slope takes: the slope goes to val[i + 1]).
        public double Diode(int i, double v, bool limit)
        {
            double isat = this.ok[i];
            double nvt = this.ok[i + 1];
            double bv = this.ok[i + 2];
            double ibv = this.ok[i + 3];
            double at = v;
            if(limit)
            {
                double old = this.vold[i];
                double crit = nvt * Math.Log(nvt / (1.4142135623730951 * isat));
                if(at > crit && Math.Abs(at - old) > 2 * nvt)
                {
                    if(old > 0)
                    {
                        double arg = 1 + (at - old) / nvt;
                        at = arg > 0 ? old + nvt * Math.Log(arg) : crit;
                    }
                    else at = nvt * Math.Log(at / nvt);
                    this.limited = true;
                }
                else if(bv > 0 && at < -bv - 10 * nvt && at < old - 2 * nvt)
                {
                    at = Math.Max(at, Math.Min(old, -bv) - 2 * nvt);
                    this.limited = true;
                }
                this.vold[i] = at;
            }
            double g = 0;
            double c = 0;
            if(bv > 0 && at < -bv + nvt * Math.Log(ibv / isat))    // from where the breakdown's current is the leakage's, so that there is no step
            {
                double z = Math.Exp(Math.Min(-(at + bv) / nvt, 60.0));
                c = -ibv * z;
                g = ibv * z / nvt;
            }
            else if(at > -40 * nvt)
            {
                double q = at / nvt;
                double z = Math.Exp(Math.Min(q, 60.0));
                c = isat * (z - 1);
                g = isat * z / nvt;
                if(q > 60)
                {
                    c += (at - 60 * nvt) * g;
                }
            }
            else c = -isat;
            g += 1e-12;
            c += 1e-12 * at;
            this.val[i + 1] = g;
            return c + g * (v - at);
        }

        // SPICE's level 1 MOSFET without body effect: the drain's current for vgs, vds. Constants: threshold, kp, 1 or -1 (P).
        public double Mos(int i, double vgs, double vds)
        {
            double s = this.ok[i + 2];
            double vg = s * vgs;
            double vd = s * vds;
            double sign = s;
            bool swap = vd < 0;
            if(swap)
            {
                vg = vg - vd;
                vd = -vd;
                sign = -s;
            }
            double on = vg - this.ok[i];
            double kp = this.ok[i + 1];
            double c = 0;
            double gm = 0;
            double gd = 1e-12;
            if(on > 0)
            {
                if(on <= vd)
                {
                    c = kp * on * on / 2;
                    gm = kp * on;
                }
                else
                {
                    c = kp * vd * (on - vd / 2);
                    gm = kp * vd;
                    gd += kp * (on - vd);
                }
            }
            c += 1e-12 * vd;
            if(swap)
            {
                this.val[i + 1] = -gm;
                this.val[i + 2] = gm + gd;
            }
            else
            {
                this.val[i + 1] = gm;
                this.val[i + 2] = gd;
            }
            return sign * c;
        }

        // After an input stepped: the linear part of F and of its slopes.
        public void Refresh()
        {
            int[] _gRow = this.gRow;
            int[] _gVar = this.gVar;
            int[] _gPos = this.gPos;
            double[] _gVal = this.gVal;
            double[] _k0 = this.k0;
            int[] _eFrom = this.eFrom;
            int[] _eTo = this.eTo;
            int[] _eLinear = this.eLinear;
            int[] _eRow1 = this.eRow1;
            int[] _eRow2 = this.eRow2;
            int[] _op = this.op;
            int[] _oa = this.oa;
            double[] _x = this.x;
            double[] _u = this.u;
            double[] _jl = this.jl;
            double[] _jf = this.jf;
            double[] _fl = this.fl;
            double[] _val = this.val;
            double[] _adj = this.adj;
            double[] _y = this.y;
            double[] _lp = this.lp;
            double[] _lpl = this.lpl;
            int nn = this.n;
            for(int i = 0; i < this.nz; i++) _jl[i] = 0;
            for(int i = 0; i < _lpl.Length; i++) _lpl[i] = 0;
            for(int i = 0; i < nn; i++) _fl[i] = _k0[i];
            for(int i = 0; i < _gRow.Length; i++)
            {
                int v = _gVar[i];
                if(v < nn) _jl[_gPos[i]] += _gVal[i];
                else if(v < nn + this.np) _lpl[_gRow[i] * this.np + v - nn] += _gVal[i];
                else _fl[_gRow[i]] += _gVal[i] * _u[v - nn - this.np];
            }
            for(int i = 0; i < this.nz; i++) _jf[i] = 0;
            for(int i = 0; i < _lp.Length; i++) _lp[i] = 0;
            for(int i = 0; i < nn; i++) _y[i] = _x[i];
            for(int e = 0; e < _eFrom.Length; e++)
            {
                if(_eLinear[e] == 0) continue;
                double c = this.Tape(e, true, false);
                for(int i = _eFrom[e]; i < _eTo[e]; i++)         // the value at x = p = 0
                {
                    if(_op[i] == 1 && _oa[i] < nn + this.np) c -= _adj[i] * _val[i];
                }
                if(_eRow1[e] >= 0) _fl[_eRow1[e]] += c;
                if(_eRow2[e] >= 0) _fl[_eRow2[e]] -= c;
            }
            for(int i = 0; i < this.nz; i++) _jl[i] += _jf[i];
            for(int i = 0; i < _lpl.Length; i++) _lpl[i] += _lp[i];
        }

        // F at y (and the ports as they are), into f; with slopes, dF/dx into jf and dF/dp into lp.
        public void Eval(bool slopes, bool limit)
        {
            int[] _cpRow = this.cpRow;
            int[] _cpCol = this.cpCol;
            double[] _cpVal = this.cpVal;
            int[] _eFrom = this.eFrom;
            int[] _eLinear = this.eLinear;
            int[] _eRow1 = this.eRow1;
            int[] _eRow2 = this.eRow2;
            int[] _rowAt = this.rowAt;
            double[] _p = this.p;
            double[] _dp = this.dp;
            double[] _jl = this.jl;
            double[] _jf = this.jf;
            double[] _fl = this.fl;
            double[] _y = this.y;
            double[] _lp = this.lp;
            double[] _lpl = this.lpl;
            int[] _matFrom = this.matFrom;
            int[] _matPos = this.matPos;
            int[] _matCol = this.matCol;
            int nn = this.n;
            this.evals++;
            double[] ff = this.f;
            for(int i = 0; i < nn; i++) ff[i] = _fl[i];
            for(int k = 0; k < nn; k++)
            {
                int row = _rowAt[k];
                int c = _matFrom[k];
                int end = _matFrom[k + 1];
                double s = 0;
                for(; c < end; c++) s += _jl[_matPos[c]] * _y[_matCol[c]];
                ff[row] += s;
            }
            for(int j = 0; j < this.np; j++)
            {
                double v = _p[j];
                for(int i = 0; i < nn; i++) ff[i] += _lpl[i * this.np + j] * v;
            }
            for(int i = 0; i < _cpRow.Length; i++) ff[_cpRow[i]] += _cpVal[i] * _dp[_cpCol[i]];
            if(slopes)
            {
                for(int i = 0; i < this.nz; i++) _jf[i] = _jl[i];
                for(int i = 0; i < _lp.Length; i++) _lp[i] = _lpl[i];
            }
            for(int e = 0; e < _eFrom.Length; e++)
            {
                if(_eLinear[e] == 1) continue;
                double c = this.Tape(e, slopes, limit);
                if(_eRow1[e] >= 0) ff[_eRow1[e]] += c;
                if(_eRow2[e] >= 0) ff[_eRow2[e]] -= c;
            }
        }
        public int[] matFrom;       // the linear part by rows (in the pivots' order): places and columns
        public int[] matPos;
        public int[] matCol;

        // a = jf + C g, factorised in place. lu: for each pivot its place, how many rows below, and for each of those its place,
        // how many entries, and for each of those (target, factor of the pivot's row).
        public bool Factor(double g)
        {
            int[] _cPos = this.cPos;
            double[] _cVal = this.cVal;
            double[] _jf = this.jf;
            double[] m = this.a;
            for(int i = 0; i < this.nz; i++) m[i] = _jf[i];
            for(int i = 0; i < _cPos.Length; i++) m[_cPos[i]] += g * _cVal[i];
            int[] q = this.lu;
            int at = 0;
            for(int k = 0; k < this.n; k++)
            {
                double piv = m[q[at]];
                if(!(Math.Abs(piv) > 1e-30)) return false;
                piv = 1 / piv;
                m[q[at]] = piv;
                int rows = q[at + 1];
                at += 2;
                for(int i = 0; i < rows; i++)
                {
                    int place = q[at];
                    int count = q[at + 1];
                    at += 2;
                    double l = m[place] * piv;
                    m[place] = l;
                    for(int j = 0; j < count; j++)
                    {
                        m[q[at]] -= l * m[q[at + 1]];
                        at += 2;
                    }
                }
            }
            return true;
        }

        // r -> into `to`. solve: forward, for each pivot: count, (row, place); backward from the last: count, (place, column).
        public void Solve(double[] to)
        {
            int[] _rowAt = this.rowAt;
            int[] _colAt = this.colAt;
            double[] m = this.a;
            double[] b = this.r;
            int[] q = this.solve;
            int at = 0;
            for(int k = 0; k < this.n; k++)
            {
                double v = b[_rowAt[k]];
                int count = q[at];
                at++;
                for(int i = 0; i < count; i++)
                {
                    b[q[at]] -= m[q[at + 1]] * v;
                    at += 2;
                }
            }
            for(int k = this.n - 1; k >= 0; k--)
            {
                double v = b[_rowAt[k]];
                int count = q[at + 1];
                int diag = q[at];
                at += 2;
                for(int i = 0; i < count; i++)
                {
                    v -= m[q[at]] * to[q[at + 1]];
                    at += 2;
                }
                to[_colAt[k]] = v * m[diag];
            }
        }

        // One backward Euler step of length s, solved by Newton: slower than Try() but it takes any jump. What is faster than s
        // is over at its end. The result is in y.
        public bool Newton(double s)
        {
            int nn = this.n;
            double g = 1 / s;
            for(int j = 0; j < this.np; j++) this.p[j] += s * this.dp[j];
            bool good = this.Iterate(g);
            for(int j = 0; j < this.np; j++) this.p[j] -= s * this.dp[j];
            for(int i = 0; i < nn; i++) this.xn[i] = this.y[i];
            return good;
        }

        public bool Settle()                    // the start: what can jump does, what stores holds
        {
            this.Refresh();
            if(!this.Newton(1e-13)) return false;
            for(int i = 0; i < this.n; i++) this.x[i] = this.xn[i];
            return true;
        }

        public bool Iterate(double g)
        {
            int[] _cRow = this.cRow;
            int[] _cCol = this.cCol;
            double[] _cVal = this.cVal;
            int[] _op = this.op;
            int[] _oa = this.oa;
            double[] _atol = this.atol;
            double[] _x = this.x;
            double[] _f = this.f;
            double[] _val = this.val;
            double[] _vold = this.vold;
            double[] _k1 = this.k1;
            double[] _y = this.y;
            double[] _r = this.r;
            double[] _w = this.w;
            int nn = this.n;
            for(int i = 0; i < nn; i++)
            {
                _y[i] = _x[i];
                _w[i] = _x[i];
            }
            for(int i = 0; i < _op.Length; i++) if(_op[i] == 7) _vold[i] = 0;
            bool first = true;
            for(int it = 0; it < 200; it++)
            {
                this.work += this.lu.Length + this.op.Length;
                this.limited = false;
                if(first)                                   // diodes start from where they are
                {
                    this.Eval(false, false);
                    for(int i = 0; i < _op.Length; i++) if(_op[i] == 7) _vold[i] = _val[_oa[i]];
                    first = false;
                }
                this.Eval(true, true);
                for(int i = 0; i < nn; i++) _r[i] = -_f[i];
                for(int i = 0; i < _cRow.Length; i++)
                {
                    _r[_cRow[i]] -= g * _cVal[i] * (_y[_cCol[i]] - _w[_cCol[i]]);
                }
                if(!this.Factor(g)) return false;
                this.Solve(_k1);
                double big = 0;
                for(int i = 0; i < nn; i++)
                {
                    double d = _k1[i];
                    if(!(Math.Abs(d) < 1e200)) return false;
                    big = Math.Max(big, Math.Abs(d) / (_atol[i] + this.rtol * Math.Abs(_y[i])));
                }
                double scale = it > 40 ? 0.5 : 1.0;
                for(int i = 0; i < nn; i++) _y[i] += scale * _k1[i];
                if(big < 1e-2 && !this.limited) return true;
            }
            return false;
        }

        // One step of length s, tried: xn and its error's norm (above 1: too large).
        public double Try(double s)
        {
            int[] _cRow = this.cRow;
            int[] _cCol = this.cCol;
            double[] _cVal = this.cVal;
            double[] _atol = this.atol;
            double[] _p = this.p;
            double[] _dp = this.dp;
            double[] _f = this.f;
            double[] _ft = this.ft;
            double[] _xn = this.xn;
            double[] _lp = this.lp;
            int nn = this.n;
            this.work += this.lu.Length + 3 * this.op.Length;
            double si = 1 / s;
            double[] xx = this.x;
            double[] kk1 = this.k1;
            double[] kk2 = this.k2;
            double[] kk3 = this.k3;
            double[] kk4 = this.k4;
            double[] rr = this.r;
            double[] yy = this.y;
            for(int i = 0; i < nn; i++) yy[i] = xx[i];
            this.Eval(true, false);
            bool moving = this.Moving();
            for(int i = 0; i < nn; i++)
            {
                double s1 = 0;
                if(moving) for(int j = 0; j < this.np; j++) s1 += _lp[i * this.np + j] * _dp[j];
                _ft[i] = s * s1;
            }
            if(!this.Factor(2 * si)) return 1e9;
            for(int i = 0; i < nn; i++) rr[i] = -_f[i] - 0.5 * _ft[i];
            this.Solve(kk1);
            for(int i = 0; i < nn; i++) rr[i] = -_f[i] - 1.5 * _ft[i];
            for(int i = 0; i < _cRow.Length; i++) rr[_cRow[i]] += _cVal[i] * 4 * si * kk1[_cCol[i]];
            this.Solve(kk2);
            for(int j = 0; j < this.np; j++) _p[j] += s * _dp[j];       // stages 3 and 4 are at the step's end
            for(int i = 0; i < nn; i++) yy[i] = xx[i] + 2 * kk1[i];
            this.Eval(false, false);
            for(int i = 0; i < nn; i++) rr[i] = -_f[i];
            for(int i = 0; i < _cRow.Length; i++) rr[_cRow[i]] += _cVal[i] * si * (kk1[_cCol[i]] - kk2[_cCol[i]]);
            this.Solve(kk3);
            for(int i = 0; i < nn; i++) yy[i] = xx[i] + 2 * kk1[i] + kk3[i];
            this.Eval(false, false);
            for(int i = 0; i < nn; i++) rr[i] = -_f[i];
            for(int i = 0; i < _cRow.Length; i++)
            {
                int c = _cCol[i];
                rr[_cRow[i]] += _cVal[i] * si * (kk1[c] - kk2[c] - 8 * kk3[c] / 3);
            }
            this.Solve(kk4);
            for(int j = 0; j < this.np; j++) _p[j] -= s * _dp[j];
            double err = 0;
            for(int i = 0; i < nn; i++)
            {
                double v = xx[i] + 2 * kk1[i] + kk3[i] + kk4[i];
                _xn[i] = v;
                double e = Math.Abs(kk4[i]) / (_atol[i] + this.rtol * Math.Max(Math.Abs(xx[i]), Math.Abs(v)));
                if(!(e < 1e200)) return 1e9;
                if(e > err) err = e;
            }
            return err;
        }

        // One accepted step, to `until` at most. Counted in the results and in the period being recorded.
        public void Step(double until, double most)
        {
            double[] _atol = this.atol;
            double[] _x = this.x;
            double[] _p = this.p;
            double[] _dp = this.dp;
            double[] _xn = this.xn;
            double[] _lo = this.lo;
            double[] _hi = this.hi;
            double[] _area = this.area;
            int nn = this.n;
            double left = until - this.t;
            double s = Math.Min(this.h, most);
            bool cut = false;
            if(s >= left * 0.999)
            {
                s = left;
                cut = true;
            }
            else if(s > left * 0.5) s = left * 0.5;
            if(left <= this.floor)
            {
                s = left;
                cut = true;
            }
            else if(s < this.floor || this.jump)
            {
                s = this.floor;
                cut = false;
            }
            for(int tries = 0; tries < 60; tries++)
            {
                double err = 0;
                bool newton = this.jump || s <= this.floor;
                if(newton) err = this.Newton(s) ? 0.2 : 1e9;
                else err = this.Try(s);
                this.jump = false;
                double grow = Math.Min(5.0, Math.Max(0.1, 0.85 / Math.Exp(Math.Log(Math.Max(err, 1e-9)) / 3)));
                if(err <= 1)
                {
                    this.steps++;
                    this.squared = newton;
                    this.lastStep = s;
                    double half = s / 2;
                    double big = 0;             // what is still to come at this rate, in tolerances
                    for(int i = 0; i < nn; i++)
                    {
                        double v = _xn[i];
                        double was = _x[i];
                        if(v < _lo[i]) _lo[i] = v;
                        if(v > _hi[i]) _hi[i] = v;
                        _area[i] += newton ? s * v : half * (v + was);
                        big = Math.Max(big, Math.Abs(v - was) / _atol[i] * Math.Max(this.slowest, 1.0));
                        if(!(Math.Abs(v) < 1e9)) this.failed = true;        // blocks that drive each other apart
                        _x[i] = v;
                    }
                    this.tArea += s;
                    for(int j = 0; j < this.np; j++) _p[j] += s * _dp[j];
                    this.t = cut ? until : this.t + s;
                    if(cut && !newton) grow = Math.Min(1e3, 0.85 / Math.Exp(Math.Log(Math.Max(err, 1e-9)) / 3));     // cut short: as far as its error allows
                    this.h = grow * s;
                    if(this.period == 0 && !this.Moving() && this.h > 0.05 && big < 0.1 * s) this.asleep = true;
                    return;
                }
                this.refused++;
                cut = false;
                s = newton ? s / 4 : Math.Max(s * grow, this.floor);
                if(s < 1e-15) break;
            }
            this.failed = true;
            this.t = until;
        }

        public bool Moving()
        {
            for(int j = 0; j < this.np; j++) if(this.dp[j] != 0) return true;
            return false;
        }

        public void ResetStats()                // from the next advance on
        {
            this.takenAll = true;
        }

        public void BeginStats()
        {
            this.takenAll = false;
            for(int i = 0; i < this.n; i++)
            {
                this.lo[i] = this.leaping ? this.w[i] : this.x[i];
                this.hi[i] = this.lo[i];
                this.area[i] = 0;
            }
            this.tArea = 0;
        }

        // -- PWM leaps: after periods with changes d2, then d1, the m-th from now adds d1 + m (d1 - d2)
        public double Shift(int i, double m)
        {
            return m * this.d1[i] + m * (m + 1) / 2 * (this.d1[i] - this.d2[i]);
        }

        public void LeapState(double at, double[] to)
        {
            double[] _orbitT = this.orbitT;
            double[] _orbitX = this.orbitX;
            double[] _d1 = this.d1;
            double m = Math.Floor((at - this.leapAt) / this.period + 1e-9);
            double phase = at - this.leapAt - m * this.period;
            if(phase < 1e-9 * this.period) phase = 0;           // just before the edge there
            int k = 1;
            while(k < this.orbitN - 1 && _orbitT[k] < phase) k++;
            double t0 = _orbitT[k - 1];
            double t1 = _orbitT[k];
            double z = t1 > t0 ? Math.Min(1.0, Math.Max(0.0, (phase - t0) / (t1 - t0))) : 0;
            for(int i = 0; i < this.n; i++)
            {
                double v0 = _orbitX[(k - 1) * this.n + i];
                double v1 = _orbitX[k * this.n + i];
                to[i] = v0 + z * (v1 - v0) + _d1[i] + this.Shift(i, m);
            }
        }

        // Results over [from, to] inside a leap, from the recorded period.
        public void LeapStats(double from, double to)
        {
            double[] _w = this.w;
            double[] _lo = this.lo;
            double[] _hi = this.hi;
            double[] _area = this.area;
            double[] _orbitX = this.orbitX;
            double[] _d1 = this.d1;
            double[] _meanWas = this.meanWas;
            double m0 = (from - this.leapAt) / this.period;
            double m1 = (to - this.leapAt) / this.period;
            double span = to - from;
            bool whole = m1 - m0 >= 1 - 1e-6;
            for(int i = 0; i < this.n; i++)
            {
                double s0 = _d1[i] + this.Shift(i, Math.Max(0.0, m0 - 0.5));
                double s1 = _d1[i] + this.Shift(i, Math.Max(0.0, m1 - 0.5));
                double low = 1e300;
                double high = -1e300;
                for(int k = 0; k < this.orbitN; k++)
                {
                    double v = _orbitX[k * this.n + i];
                    if(v < low) low = v;
                    if(v > high) high = v;
                }
                if(whole)
                {
                    _lo[i] = Math.Min(_lo[i], low + Math.Min(s0, s1));
                    _hi[i] = Math.Max(_hi[i], high + Math.Max(s0, s1));
                }
                double turns = Math.Floor(m1 + 1e-9) - Math.Floor(m0 + 1e-9);
                double part = this.OrbitArea(i, (m1 + 1e-9 - Math.Floor(m1 + 1e-9)) * this.period)
                    - this.OrbitArea(i, (m0 + 1e-9 - Math.Floor(m0 + 1e-9)) * this.period);
                _area[i] += turns * this.period * _meanWas[i] + part + span * (s0 + s1) / 2;
            }
            this.tArea += span;
            if(!whole)
            {
                double at = from;
                for(int k = 0; k < 24; k++)
                {
                    at += span / 24;
                    this.LeapState(at, _w);
                    for(int i = 0; i < this.n; i++)
                    {
                        if(_w[i] < _lo[i]) _lo[i] = _w[i];
                        if(_w[i] > _hi[i]) _hi[i] = _w[i];
                    }
                }
            }
        }

        public void EndLeap()                   // back to equations at t: an input, a port or the leap's end
        {
            if(!this.leaping) return;
            this.LeapState(this.t, this.w);
            for(int i = 0; i < this.n; i++) this.x[i] = this.w[i];
            this.leaping = false;
        }

        public void Record(double phase)
        {
            if(this.orbitN >= 599)
            {
                this.orbitOn = false;
                return;
            }
            this.orbitT[this.orbitN] = phase;
            for(int i = 0; i < this.n; i++) this.orbitX[this.orbitN * this.n + i] = this.x[i];
            this.orbitN++;
        }

        public void StartPeriod()
        {
            this.orbitN = 0;
            this.orbitOn = true;
            this.pStart = this.t;
            for(int i = 0; i < this.n; i++) this.xs[i] = this.x[i];
            this.Record(0);
        }

        public double OrbitArea(int i, double phase)    // of the recorded period, up to a phase
        {
            double[] at = this.orbitT;
            double[] xx = this.orbitX;
            int nn = this.n;
            double sum = 0;
            for(int k = 1; k < this.orbitN; k++)
            {
                double t0 = at[k - 1];
                double t1 = at[k];
                double v0 = xx[(k - 1) * nn + i];
                double v1 = xx[k * nn + i];
                if(t1 > phase)
                {
                    double z = (phase - t0) / (t1 - t0);
                    return sum + (phase - t0) * (v0 + z * (v1 - v0) / 2);
                }
                sum += (t1 - t0) * (v0 + v1) / 2;
            }
            return sum;
        }

        public double PeriodMean(int i)
        {
            double[] _orbitT = this.orbitT;
            double[] _orbitX = this.orbitX;
            double sum = 0;
            for(int k = 1; k < this.orbitN; k++)
            {
                sum += (_orbitT[k] - _orbitT[k - 1]) * (_orbitX[k * this.n + i] + _orbitX[(k - 1) * this.n + i]) / 2;
            }
            return sum / this.period;
        }

        // A recorded period has ended: how many of the next can be leapt over.
        public void EndPeriod(double leapTol)
        {
            double[] _atol = this.atol;
            double[] _mem = this.mem;
            double[] _x = this.x;
            double[] _xs = this.xs;
            double[] _d1 = this.d1;
            double[] _meanWas = this.meanWas;
            double[] _d2 = this.d2;
            double[] _predicted = this.predicted;
            double ratio = 0;                   // of the second difference, in errors of one
            double off = 0;
            double most = 0;                    // of what a period adds
            for(int i = 0; i < this.n; i++)
            {
                double unit = _atol[i] + this.rtol * Math.Abs(_x[i]);
                _d2[i] = _d1[i];
                double mean = this.PeriodMean(i);
                _d1[i] = mean - _meanWas[i];
                _meanWas[i] = mean;
                double turn = Math.Abs(_d1[i] - this.stepWas[i]);
                this.stepWas[i] = _d1[i];
                if(_mem[i] < this.period / 2)                       // set anew in every period: its mean says how it moves
                {
                    _d2[i] = _d1[i];
                    if(this.seen[i] == 1)
                    {
                        ratio = Math.Max(ratio, turn / (3 * unit));
                        if(turn > unit) most = Math.Max(most, turn / unit);
                    else if(2 * turn < Math.Abs(_d1[i])) most = Math.Max(most, Math.Abs(_d1[i]) / unit);      // adrift, as with every switch off
                    }
                    continue;
                }
                _d1[i] = _x[i] - _xs[i];
                most = Math.Max(most, Math.Abs(_d1[i]) / unit);
                ratio = Math.Max(ratio, Math.Abs(_d1[i] - _d2[i]) / unit);
                if(this.checkLeap && this.dSeen == 1) off = Math.Max(off, Math.Abs(_d1[i] - _predicted[i]) * this.leapM / unit);
            }
            if(this.checkLeap && this.dSeen == 1)       // the second period after a leap: the first one still feels the landing
            {
                this.checkLeap = false;
                if(off > this.leapErr) this.leapErr = off;
                if(off > leapTol) this.leapMax = Math.Max(3.0, Math.Floor(this.leapM / 2));
                else if(off < leapTol / 4) this.leapMax = Math.Min(1e6, this.leapMax * 3);
            }
            else if(!this.checkLeap && this.leapMax < 20) this.leapMax = this.leapMax + 1;
            this.dSeen++;
            if(this.dSeen < 3 || !this.orbitOn) return;
            double m = Math.Floor(Math.Min(this.leapMax, Math.Sqrt(2 * 2 * leapTol / Math.Max(ratio, 1e-12))));
            double still = Math.Min(1e6, Math.Floor(0.2 * leapTol / Math.Max(most, 1e-12)));
            if(still > m && still >= 3)             // next to nothing moves: straight on, for the second difference is only noise
            {
                m = still;
                for(int i = 0; i < this.n; i++)
                {
                    if(_mem[i] < this.period / 2) _d1[i] = 0;
                    _d2[i] = _d1[i];
                }
            }
            if(m < 3) return;
            this.leaping = true;
            this.leaps++;
            this.leapAt = this.t;
            this.leapM = m;
            for(int i = 0; i < this.n; i++)
            {
                _predicted[i] = _d1[i] + (m + 2) * (_d1[i] - _d2[i]);
                this.w[i] = _x[i];
            }
        }
    }

    // The blocks together, with their inputs. Time runs in Advance(); inputs change between two advances, or at times given ahead.
    public class BakedModel
    {
        public BakedBlock[] blocks;
        public int nIn;                 // inputs
        public double[] level;          // each input's level, or its PWM
        public double[] hz;             // 0: a level
        public double[] duty;
        public double[] since;          // when the PWM started
        public int[] lkFromBlock;       // links: a block's unknown that is another's port
        public int[] lkFromVar;
        public int[] lkToBlock;
        public int[] lkToPort;
        public double[] lkTol;          // a change that wakes the other block
        public int[] lkCurrent;         // 1: a current, 0: a voltage. Links to one port stand together: they add up
        public double t;
        public double leapTol;
        public double mostWork;         // of the blocks since ResetWork: a model that needs more has gone wrong, and stops
        public double[] evT;            // changes given ahead: when, which input, its level
        public int[] evIn;
        public double[] evV;
        public int evN;
        public int noLeaps;             // 1: this circuit's PWM periods are all followed
        public bool leapsAllowed;
        public bool afresh;             // a changed PWM starts at a rising edge, as cosim_spice.py's do: for comparisons
        public double round;            // the next round's length

        public void Prepare()
        {
            this.level = new double[this.nIn];
            this.hz = new double[this.nIn];
            this.duty = new double[this.nIn];
            this.since = new double[this.nIn];
            this.evT = new double[4096];
            this.evIn = new int[4096];
            this.evV = new double[4096];
            this.evN = 0;
            this.t = 0;
            this.leapTol = 0.5;
            this.mostWork = 1e300;
            this.leapsAllowed = this.noLeaps == 0;
            this.round = 2e-6;
            for(int b = 0; b < this.blocks.Length; b++) this.blocks[b].Prepare();
        }

        // The operating point for the inputs as they are: every block settled, over and over until the ports agree, then time
        // until nothing moves.
        public bool Start(double[] levels)
        {
            for(int i = 0; i < this.nIn; i++) this.level[i] = levels[i];
            for(int b = 0; b < this.blocks.Length; b++)
            {
                BakedBlock k = this.blocks[b];
                for(int i = 0; i < k.nu; i++) k.u[i] = this.level[k.inputs[i]];
                k.Refresh();
            }
            bool good = true;
            double span = 1e-6;
            for(int round = 0; round < 60 && good; round++)
            {
                double end = this.t + span;
                for(int b = 0; b < this.blocks.Length; b++)
                {
                    BakedBlock k = this.blocks[b];
                    k.asleep = false;
                    if(round == 0) good = good && k.Settle();
                }
                this.Advance(end);
                if(this.Failed()) return false;
                span = Math.Min(span * 2, 20.0);
                bool still = true;
                for(int b = 0; b < this.blocks.Length; b++)
                {
                    if(!this.blocks[b].asleep) still = false;
                    if(this.blocks[b].failed) good = false;
                }
                if(still && round > 30) break;
            }
            this.t = 0;
            for(int b = 0; b < this.blocks.Length; b++)
            {
                BakedBlock k = this.blocks[b];
                k.t = 0;
                k.steps = 0;
                k.refused = 0;
                k.evals = 0;
                k.asleep = false;
                for(int j = 0; j < k.np; j++) k.dp[j] = 0;
                k.ResetStats();
            }
            return good;
        }

        // An unknown's last value, minimum, maximum and mean since ResetStats
        public double[] Take(int block, int i)
        {
            BakedBlock k = this.blocks[block];
            double[] got = new double[4];
            got[0] = k.leaping ? k.w[i] : k.x[i];
            got[1] = Math.Min(k.lo[i], got[0]);
            got[2] = Math.Max(k.hi[i], got[0]);
            got[3] = k.tArea > 0 ? k.area[i] / k.tArea : got[0];
            return got;
        }

        public double LevelAt(int i, double at)
        {
            if(this.hz[i] <= 0) return this.level[i];
            double turns = (at + 2e-11 - this.since[i]) * this.hz[i];
            double phase = turns - Math.Floor(turns);
            return phase < this.duty[i] ? 1.0 : 0.0;
        }

        // the next edge of input i after `at`
        public double Edge(int i, double at)
        {
            double turns = (at + 2e-11 - this.since[i]) * this.hz[i];
            double whole = Math.Floor(turns);
            double phase = turns - whole;
            return this.since[i] + (phase < this.duty[i] ? whole + this.duty[i] : whole + 1) / this.hz[i];
        }

        public void SetLevel(int i, double v)
        {
            if(this.hz[i] <= 0 && this.level[i] == v) return;
            this.level[i] = v;
            this.hz[i] = 0;
            this.Changed(i);
        }

        public void SetPwm(int i, double f, double d)
        {
            if(d <= 0 || d >= 1)
            {
                this.SetLevel(i, d >= 1 ? 1.0 : 0.0);
                return;
            }
            if(this.hz[i] == f && this.duty[i] == d) return;
            double start = this.t;
            if(this.hz[i] == f && !this.afresh) start = this.since[i] + Math.Floor((this.t - this.since[i]) * f) / f;      // the counter runs on
            for(int j = 0; j < this.nIn && this.hz[i] != f && !this.afresh; j++)   // channels of one timer count together
            {
                if(j != i && this.hz[j] == f) start = this.since[j] + Math.Floor((this.t - this.since[j]) * f) / f;
            }
            this.hz[i] = f;
            this.duty[i] = d;
            this.since[i] = start;
            this.Changed(i);
        }

        // `v` for input i at time `at`, which is still to come
        public void Later(double at, int i, double v)
        {
            if(this.evN >= 4095) return;
            int k = this.evN;
            while(k > 0 && this.evT[k - 1] > at)
            {
                this.evT[k] = this.evT[k - 1];
                this.evIn[k] = this.evIn[k - 1];
                this.evV[k] = this.evV[k - 1];
                k--;
            }
            this.evT[k] = at;
            this.evIn[k] = i;
            this.evV[k] = v;
            this.evN++;
        }

        public void Cancel(int i)       // what was given ahead for input i
        {
            int left = 0;
            for(int k = 0; k < this.evN; k++)
            {
                if(this.evIn[k] == i) continue;
                this.evT[left] = this.evT[k];
                this.evIn[left] = this.evIn[k];
                this.evV[left] = this.evV[k];
                left++;
            }
            this.evN = left;
        }

        public void Changed(int i)
        {
            this.round = 2e-6;
            for(int b = 0; b < this.blocks.Length; b++)
            {
                BakedBlock k = this.blocks[b];
                for(int j = 0; j < k.nu; j++)
                {
                    if(k.inputs[j] != i) continue;
                    k.EndLeap();
                    k.asleep = false;
                    k.dSeen = 0;
                    k.checkLeap = false;
                    k.leapMax = 8;
                    k.orbitOn = false;
                    k.period = 0;
                    double f = 0;
                    bool same = true;
                    for(int m = 0; m < k.nu; m++)
                    {
                        double g = this.hz[k.inputs[m]];
                        if(g <= 0) continue;
                        f = Math.Max(f, g);
                    }
                    for(int m = 0; m < k.nu; m++)               // one much slower is no part of the period: its edges end a leap
                    {
                        double g = this.hz[k.inputs[m]];
                        if(g > f / 20 && g != f) same = false;
                    }
                    if(f > 0) k.period = 1 / f;
                    if(f > 0 && !same) k.period = -1 / f;               // several, not in step: no leaps
                    this.Inputs(k);
                    break;
                }
            }
        }

        // the next edge, from `at` on, of a PWM much slower than the block's period
        public double SlowEdge(BakedBlock k, double at)
        {
            double next = 1e300;
            for(int j = 0; j < k.nu; j++)
            {
                double f = this.hz[k.inputs[j]];
                if(f > 0 && f * k.period < 0.5) next = Math.Min(next, this.Edge(k.inputs[j], at));
            }
            return next;
        }

        // The block's inputs as they are just after its time; settled if one stepped.
        public bool Inputs(BakedBlock k)
        {
            bool stepped = false;
            for(int j = 0; j < k.nu; j++)
            {
                double v = this.LevelAt(k.inputs[j], k.t);
                if(v != k.u[j])
                {
                    k.u[j] = v;
                    stepped = true;
                }
            }
            if(!stepped) return false;
            k.asleep = false;
            k.Refresh();
            k.jump = true;
            return true;
        }

        public void Advance(double until)
        {
            while(this.evN > 0 && this.evT[0] <= until)
            {
                double at = Math.Max(this.evT[0], this.t);
                int i = this.evIn[0];
                double v = this.evV[0];
                this.evN--;
                for(int k = 0; k < this.evN; k++)
                {
                    this.evT[k] = this.evT[k + 1];
                    this.evIn[k] = this.evIn[k + 1];
                    this.evV[k] = this.evV[k + 1];
                }
                this.Until(at);
                this.SetLevel(i, v);
            }
            this.Until(until);
        }

        // The blocks see each other one round late: short rounds just after a change, then longer ones
        public void Until(double until)
        {
            while(this.t < until)
            {
                double to = this.t + this.round;
                if(this.blocks.Length == 1 || this.lkToBlock.Length == 0 || to > until - this.round / 2) to = until;
                this.round = this.round * 2;
                this.Blocks(to);
            }
        }

        public void ResetWork(double most)
        {
            this.mostWork = most;
            for(int b = 0; b < this.blocks.Length; b++) this.blocks[b].work = 0;
        }

        public bool Failed()
        {
            double sum = 0;
            bool bad = false;
            for(int b = 0; b < this.blocks.Length; b++)
            {
                sum += this.blocks[b].work;
                if(this.blocks[b].failed) bad = true;
            }
            if(sum > this.mostWork) for(int b = 0; b < this.blocks.Length; b++) this.blocks[b].failed = true;
            return bad || sum > this.mostWork;
        }

        public void Blocks(double until)
        {
            double span = until - this.t;
            if(this.Failed())
            {
                this.t = until;
                return;
            }
            for(int b = 0; b < this.blocks.Length; b++)
            {
                BakedBlock k = this.blocks[b];
                for(int j = 0; j < k.np; j++) k.dp[j] = 0;
                if(k.takenAll) k.BeginStats();
            }
            double sum = 0;
            for(int l = 0; l < this.lkToBlock.Length; l++)
            {
                BakedBlock from = this.blocks[this.lkFromBlock[l]];
                BakedBlock to = this.blocks[this.lkToBlock[l]];
                int i = this.lkFromVar[l];
                bool mean = this.lkCurrent[l] == 1 || from.period != 0;         // of what a PWM shakes, the mean goes over
                sum += mean ? from.meanOf[i] : from.x[i];
                if(l + 1 < this.lkToBlock.Length && this.lkToBlock[l + 1] == this.lkToBlock[l] && this.lkToPort[l + 1] == this.lkToPort[l]) continue;
                double v = sum;                 // the currents taken from one net come as one
                sum = 0;
                int port = this.lkToPort[l];
                double off = Math.Abs(v - to.p[port]);
                if(off < this.lkTol[l] && (to.asleep || to.leaping || off < this.lkTol[l] / 20)) continue;
                if(to.leaping)
                {
                    to.EndLeap();
                    this.Inputs(to);
                    to.dSeen = 0;
                    to.orbitOn = false;
                }
                to.asleep = false;
                to.dp[port] = (v - to.p[port]) / span;
            }
            for(int b = 0; b < this.blocks.Length; b++) this.One(this.blocks[b], until);
            this.t = until;
        }

        public void One(BakedBlock k, double until)
        {
            double t0 = k.t;
            for(int i = 0; i < k.n; i++) k.areaWas[i] = k.area[i];
            double pwm = Math.Abs(k.period);
            int most0 = k.steps + 20000;                                // a block that needs more has gone wrong
            while(k.t < until && !k.failed)
            {
                if(k.steps > most0) k.failed = true;
                if(k.asleep)
                {
                    double s = until - k.t;
                    for(int i = 0; i < k.n; i++) k.area[i] += s * k.x[i];
                    k.tArea += s;
                    k.t = until;
                    break;
                }
                if(k.leaping)
                {
                    double end = k.leapAt + k.leapM * k.period;
                    double slow = this.SlowEdge(k, k.t);
                    double to = Math.Min(until, Math.Min(end, slow));
                    k.LeapStats(k.t, to);
                    k.t = to;
                    if(slow <= to && slow < end)
                    {
                        k.EndLeap();
                        this.Inputs(k);
                        k.dSeen = 0;
                        k.checkLeap = false;
                    }
                    else if(end <= until)
                    {
                        k.EndLeap();
                        this.Inputs(k);
                        k.checkLeap = true;
                        k.dSeen = 0;
                        k.StartPeriod();
                    }
                    else k.LeapState(until, k.w);
                    continue;
                }
                double stop = until;
                double edge = 1e300;
                if(pwm > 0)
                {
                    for(int j = 0; j < k.nu; j++) if(this.hz[k.inputs[j]] > 0) edge = Math.Min(edge, this.Edge(k.inputs[j], k.t));
                    if(k.period > 0 && !k.orbitOn && this.leapsAllowed) k.StartPeriod();
                    if(k.orbitOn) stop = Math.Min(stop, k.pStart + k.period);
                }
                stop = Math.Min(stop, edge);
                bool slows = k.orbitOn && this.SlowEdge(k, k.t) <= stop;
                double most = k.orbitOn ? k.period / 16 : 1e300;
                while(k.t < stop && !k.failed && !k.asleep)
                {
                    k.Step(stop, most);
                    if(k.orbitOn && k.squared) k.Record(k.t - k.lastStep - k.pStart);
                    if(k.orbitOn) k.Record(k.t - k.pStart);
                }
                if(slows)
                {
                    k.orbitOn = false;                                  // the period with this edge in it is like no other
                    k.dSeen = 0;
                }
                if(k.asleep || pwm == 0) continue;
                bool ends = k.orbitOn && k.t >= k.pStart + k.period - 1e-11;
                if(ends) k.EndPeriod(this.leapTol);
                if(k.leaping) continue;                                 // the edge here comes after the leap
                if(this.Inputs(k) && k.orbitOn) k.Record(k.t - k.pStart);
                if(ends) k.StartPeriod();
            }
            double all = until - t0;
            for(int i = 0; i < k.n; i++) k.meanOf[i] = (k.area[i] - k.areaWas[i]) / all;
        }
    }
}
