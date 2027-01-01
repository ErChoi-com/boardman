// Made from BakedCircuit.cs by kicad_mcp/bake/to_js.py. Change that file, not this one.
export class BakedBlock
{
    // structure and values, set by the loader
    n;
    np;
    nu;
    nz;              // entries of the matrix, with the ones elimination fills in
    inputs;        // u -> the model's input
    cPos;          // C's entries: place in the matrix, row, column
    cRow;
    cCol;
    cVal;
    cpRow;         // and those of C on ports
    cpCol;
    cpVal;
    gRow;          // linear terms: row, variable (x, then p, then u), place in the matrix or -1
    gVar;
    gPos;
    gVal;
    k0;         // constant terms
    eFrom;         // elements: a tape of operations each; first, end
    eTo;
    eLinear;       // 1: linear in x and p for given inputs, worked out only when an input steps
    eRow1;         // the rows it adds to (+) and takes from (-), or -1
    eRow2;
    op;            // the tapes: operation, its two arguments (places in the tape), a constant
    oa;
    ob;
    ok;
    pos1;          // for a variable: where d(element) / d(variable) goes for each row, or -1
    pos2;
    lu;            // the elimination, see Factor()
    solve;
    rowAt;         // k-th pivot's row and column
    colAt;
    atol;       // what counts as an error of one, per unknown, and its share of the value
    rtol;
    seen;          // 1: someone reads it from outside
    slowest;      // the longest time constant of all it stores
    mem;        // how long each unknown remembers, seconds: what forgets within a period is set anew in each
    // state
    t;
    x;
    p;
    dp;         // slope of the ports
    u;
    h;
    asleep;
    failed;
    steps;
    refused;
    evals;
    // work
    a;          // the matrix
    jl;         // its part that only changes with an input
    jf;         // dF/dx where it was last worked out
    fl;         // F's linear terms on u, and the constants
    f;
    ft;
    val;
    adj;
    vold;       // diodes: the voltage of the last iteration
    k1;
    k3;
    k4;
    k2;
    y;
    r;
    w;
    xn;
    lp;         // linear terms on ports and element slopes on them, n x np
    lpl;
    limited;
    worst;
    // results since they were last taken
    lo;
    hi;
    area;
    tArea;
    // PWM leaps
    period;       // of the PWMs in this block, 0: none, or they don't share one
    pStart;       // a period's start
    orbitT;
    orbitX;
    orbitN;
    orbitOn;
    xs;         // x at the period's start
    d1;
    meanWas;
    stepWas;
    d2;
    dSeen;
    leaping;
    leapAt;
    leapM;
    leapMax;
    leapErr;
    leaps;
    predicted;
    checkLeap;
    meanOf;     // over the last advance
    areaWas;
    lastStep;
    squared;        // that step went by Newton: what jumped did so at its start
    takenAll;
    work;         // operations done, 5 to 20 ns each
    floor;        // the shortest step: what is over sooner is not followed, only its end (set by the loader)
    jump;           // an input stepped: the next step starts with Newton

    Prepare()
    {
        this.x = new Float64Array(this.n);
        this.p = new Float64Array(this.np);
        this.dp = new Float64Array(this.np);
        this.u = new Float64Array(this.nu);
        this.a = new Float64Array(this.nz);
        this.jl = new Float64Array(this.nz);
        this.jf = new Float64Array(this.nz);
        this.fl = new Float64Array(this.n);
        this.f = new Float64Array(this.n);
        this.ft = new Float64Array(this.n);
        this.val = new Float64Array(this.op.length);
        this.adj = new Float64Array(this.op.length);
        this.vold = new Float64Array(this.op.length);
        this.k1 = new Float64Array(this.n);
        this.k2 = new Float64Array(this.n);
        this.k3 = new Float64Array(this.n);
        this.k4 = new Float64Array(this.n);
        this.y = new Float64Array(this.n);
        this.r = new Float64Array(this.n);
        this.w = new Float64Array(this.n);
        this.xn = new Float64Array(this.n);
        this.lp = new Float64Array(this.n * this.np);
        this.lpl = new Float64Array(this.n * this.np);
        this.lo = new Float64Array(this.n);
        this.hi = new Float64Array(this.n);
        this.area = new Float64Array(this.n);
        this.orbitT = new Float64Array(600);
        this.orbitX = new Float64Array(600 * this.n);
        this.xs = new Float64Array(this.n);
        this.d1 = new Float64Array(this.n);
        this.meanWas = new Float64Array(this.n);
        this.stepWas = new Float64Array(this.n);
        this.d2 = new Float64Array(this.n);
        this.predicted = new Float64Array(this.n);
        this.meanOf = new Float64Array(this.n);
        this.areaWas = new Float64Array(this.n);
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
    Tape(e, slopes, limit)
    {
        let _eFrom = this.eFrom;
        let _eTo = this.eTo;
        let _eRow1 = this.eRow1;
        let _eRow2 = this.eRow2;
        let _op = this.op;
        let _oa = this.oa;
        let _ob = this.ob;
        let _ok = this.ok;
        let _pos1 = this.pos1;
        let _pos2 = this.pos2;
        let _p = this.p;
        let _u = this.u;
        let _y = this.y;
        let from = _eFrom[e];
        let to = _eTo[e];
        let v = this.val;
        for(let i = from; i < to; i++)
        {
            let o = _op[i];
            if(o === 1)
            {
                let k = _oa[i];
                v[i] = k < this.n ? _y[k] : k < this.n + this.np ? _p[k - this.n] : _u[k - this.n - this.np];
            }
            else if(o === 0) v[i] = _ok[i];
            else if(o === 2) v[i] = v[_oa[i]] + v[_ob[i]];
            else if(o === 3) v[i] = v[_oa[i]] - v[_ob[i]];
            else if(o === 4) v[i] = v[_oa[i]] * v[_ob[i]];
            else if(o === 5) v[i] = v[_oa[i]] / v[_ob[i]];
            else if(o === 6) v[i] = Math.sqrt(Math.max(v[_oa[i]], 0.0));
            else if(o === 7) v[i] = this.Diode(i, v[_oa[i]], limit);
            else if(o === 8) v[i] = this.Mos(i, v[_oa[i]], v[_ob[i]]);
            else if(o === 10) v[i] = Math.exp(Math.min(v[_oa[i]], 80.0));
            else if(o === 11) v[i] = Math.log(Math.max(v[_oa[i]], 1e-300));
            else if(o === 12) v[i] = Math.abs(v[_oa[i]]);
            else if(o === 13) v[i] = Math.min(v[_oa[i]], v[_ob[i]]);
            else if(o === 14) v[i] = Math.max(v[_oa[i]], v[_ob[i]]);
            // 9: room for a slope and a constant of the operation before it, which has filled it
        }
        let last = to - 1;
        while(_op[last] === 9) last--;
        let result = v[last];
        if(!slopes) return result;
        let d = this.adj;
        for(let i = from; i < to; i++) d[i] = 0;
        d[last] = 1;
        let r1 = _eRow1[e];
        let r2 = _eRow2[e];
        let m = this.jf;
        let q = this.lp;
        for(let i = last; i >= from; i--)
        {
            let g = d[i];
            if(g === 0) continue;
            let o = _op[i];
            if(o === 1)
            {
                let k = _oa[i];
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
            else if(o === 2)
            {
                d[_oa[i]] += g;
                d[_ob[i]] += g;
            }
            else if(o === 3)
            {
                d[_oa[i]] += g;
                d[_ob[i]] -= g;
            }
            else if(o === 4)
            {
                d[_oa[i]] += g * v[_ob[i]];
                d[_ob[i]] += g * v[_oa[i]];
            }
            else if(o === 5)
            {
                d[_oa[i]] += g / v[_ob[i]];
                d[_ob[i]] -= g * v[i] / v[_ob[i]];
            }
            else if(o === 6) d[_oa[i]] += v[i] > 0 ? g / (2 * v[i]) : 0;
            else if(o === 7) d[_oa[i]] += g * v[i + 1];
            else if(o === 8)
            {
                d[_oa[i]] += g * v[i + 1];
                d[_ob[i]] += g * v[i + 2];
            }
            else if(o === 10) d[_oa[i]] += g * v[i];
            else if(o === 11) d[_oa[i]] += g / Math.max(v[_oa[i]], 1e-300);
            else if(o === 12) d[_oa[i]] += v[_oa[i]] < 0 ? -g : g;
            else if(o === 13) d[v[_oa[i]] <= v[_ob[i]] ? _oa[i] : _ob[i]] += g;
            else if(o === 14) d[v[_oa[i]] >= v[_ob[i]] ? _oa[i] : _ob[i]] += g;
        }
        return result;
    }

    // SPICE's diode, with a constant for its breakdown. Its constants: is, n Vt, breakdown volts (0: none), its current
    // (behind the operation, in the room its slope takes: the slope goes to val[i + 1]).
    Diode(i, v, limit)
    {
        let isat = this.ok[i];
        let nvt = this.ok[i + 1];
        let bv = this.ok[i + 2];
        let ibv = this.ok[i + 3];
        let at = v;
        if(limit)
        {
            let old = this.vold[i];
            let crit = nvt * Math.log(nvt / (1.4142135623730951 * isat));
            if(at > crit && Math.abs(at - old) > 2 * nvt)
            {
                if(old > 0)
                {
                    let arg = 1 + (at - old) / nvt;
                    at = arg > 0 ? old + nvt * Math.log(arg) : crit;
                }
                else at = nvt * Math.log(at / nvt);
                this.limited = true;
            }
            else if(bv > 0 && at < -bv - 10 * nvt && at < old - 2 * nvt)
            {
                at = Math.max(at, Math.min(old, -bv) - 2 * nvt);
                this.limited = true;
            }
            this.vold[i] = at;
        }
        let g = 0;
        let c = 0;
        if(bv > 0 && at < -bv + nvt * Math.log(ibv / isat))    // from where the breakdown's current is the leakage's, so that there is no step
        {
            let z = Math.exp(Math.min(-(at + bv) / nvt, 60.0));
            c = -ibv * z;
            g = ibv * z / nvt;
        }
        else if(at > -40 * nvt)
        {
            let q = at / nvt;
            let z = Math.exp(Math.min(q, 60.0));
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
    Mos(i, vgs, vds)
    {
        let s = this.ok[i + 2];
        let vg = s * vgs;
        let vd = s * vds;
        let sign = s;
        let swap = vd < 0;
        if(swap)
        {
            vg = vg - vd;
            vd = -vd;
            sign = -s;
        }
        let on = vg - this.ok[i];
        let kp = this.ok[i + 1];
        let c = 0;
        let gm = 0;
        let gd = 1e-12;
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
    Refresh()
    {
        let _gRow = this.gRow;
        let _gVar = this.gVar;
        let _gPos = this.gPos;
        let _gVal = this.gVal;
        let _k0 = this.k0;
        let _eFrom = this.eFrom;
        let _eTo = this.eTo;
        let _eLinear = this.eLinear;
        let _eRow1 = this.eRow1;
        let _eRow2 = this.eRow2;
        let _op = this.op;
        let _oa = this.oa;
        let _x = this.x;
        let _u = this.u;
        let _jl = this.jl;
        let _jf = this.jf;
        let _fl = this.fl;
        let _val = this.val;
        let _adj = this.adj;
        let _y = this.y;
        let _lp = this.lp;
        let _lpl = this.lpl;
        let nn = this.n;
        for(let i = 0; i < this.nz; i++) _jl[i] = 0;
        for(let i = 0; i < _lpl.length; i++) _lpl[i] = 0;
        for(let i = 0; i < nn; i++) _fl[i] = _k0[i];
        for(let i = 0; i < _gRow.length; i++)
        {
            let v = _gVar[i];
            if(v < nn) _jl[_gPos[i]] += _gVal[i];
            else if(v < nn + this.np) _lpl[_gRow[i] * this.np + v - nn] += _gVal[i];
            else _fl[_gRow[i]] += _gVal[i] * _u[v - nn - this.np];
        }
        for(let i = 0; i < this.nz; i++) _jf[i] = 0;
        for(let i = 0; i < _lp.length; i++) _lp[i] = 0;
        for(let i = 0; i < nn; i++) _y[i] = _x[i];
        for(let e = 0; e < _eFrom.length; e++)
        {
            if(_eLinear[e] === 0) continue;
            let c = this.Tape(e, true, false);
            for(let i = _eFrom[e]; i < _eTo[e]; i++)         // the value at x = p = 0
            {
                if(_op[i] === 1 && _oa[i] < nn + this.np) c -= _adj[i] * _val[i];
            }
            if(_eRow1[e] >= 0) _fl[_eRow1[e]] += c;
            if(_eRow2[e] >= 0) _fl[_eRow2[e]] -= c;
        }
        for(let i = 0; i < this.nz; i++) _jl[i] += _jf[i];
        for(let i = 0; i < _lpl.length; i++) _lpl[i] += _lp[i];
    }

    // F at y (and the ports as they are), into f; with slopes, dF/dx into jf and dF/dp into lp.
    Eval(slopes, limit)
    {
        let _cpRow = this.cpRow;
        let _cpCol = this.cpCol;
        let _cpVal = this.cpVal;
        let _eFrom = this.eFrom;
        let _eLinear = this.eLinear;
        let _eRow1 = this.eRow1;
        let _eRow2 = this.eRow2;
        let _rowAt = this.rowAt;
        let _p = this.p;
        let _dp = this.dp;
        let _jl = this.jl;
        let _jf = this.jf;
        let _fl = this.fl;
        let _y = this.y;
        let _lp = this.lp;
        let _lpl = this.lpl;
        let _matFrom = this.matFrom;
        let _matPos = this.matPos;
        let _matCol = this.matCol;
        let nn = this.n;
        this.evals++;
        let ff = this.f;
        for(let i = 0; i < nn; i++) ff[i] = _fl[i];
        for(let k = 0; k < nn; k++)
        {
            let row = _rowAt[k];
            let c = _matFrom[k];
            let end = _matFrom[k + 1];
            let s = 0;
            for(; c < end; c++) s += _jl[_matPos[c]] * _y[_matCol[c]];
            ff[row] += s;
        }
        for(let j = 0; j < this.np; j++)
        {
            let v = _p[j];
            for(let i = 0; i < nn; i++) ff[i] += _lpl[i * this.np + j] * v;
        }
        for(let i = 0; i < _cpRow.length; i++) ff[_cpRow[i]] += _cpVal[i] * _dp[_cpCol[i]];
        if(slopes)
        {
            for(let i = 0; i < this.nz; i++) _jf[i] = _jl[i];
            for(let i = 0; i < _lp.length; i++) _lp[i] = _lpl[i];
        }
        for(let e = 0; e < _eFrom.length; e++)
        {
            if(_eLinear[e] === 1) continue;
            let c = this.Tape(e, slopes, limit);
            if(_eRow1[e] >= 0) ff[_eRow1[e]] += c;
            if(_eRow2[e] >= 0) ff[_eRow2[e]] -= c;
        }
    }
    matFrom;       // the linear part by rows (in the pivots' order): places and columns
    matPos;
    matCol;

    // a = jf + C g, factorised in place. lu: for each pivot its place, how many rows below, and for each of those its place,
    // how many entries, and for each of those (target, factor of the pivot's row).
    Factor(g)
    {
        let _cPos = this.cPos;
        let _cVal = this.cVal;
        let _jf = this.jf;
        let m = this.a;
        for(let i = 0; i < this.nz; i++) m[i] = _jf[i];
        for(let i = 0; i < _cPos.length; i++) m[_cPos[i]] += g * _cVal[i];
        let q = this.lu;
        let at = 0;
        for(let k = 0; k < this.n; k++)
        {
            let piv = m[q[at]];
            if(!(Math.abs(piv) > 1e-30)) return false;
            piv = 1 / piv;
            m[q[at]] = piv;
            let rows = q[at + 1];
            at += 2;
            for(let i = 0; i < rows; i++)
            {
                let place = q[at];
                let count = q[at + 1];
                at += 2;
                let l = m[place] * piv;
                m[place] = l;
                for(let j = 0; j < count; j++)
                {
                    m[q[at]] -= l * m[q[at + 1]];
                    at += 2;
                }
            }
        }
        return true;
    }

    // r -> into `to`. solve: forward, for each pivot: count, (row, place); backward from the last: count, (place, column).
    Solve(to)
    {
        let _rowAt = this.rowAt;
        let _colAt = this.colAt;
        let m = this.a;
        let b = this.r;
        let q = this.solve;
        let at = 0;
        for(let k = 0; k < this.n; k++)
        {
            let v = b[_rowAt[k]];
            let count = q[at];
            at++;
            for(let i = 0; i < count; i++)
            {
                b[q[at]] -= m[q[at + 1]] * v;
                at += 2;
            }
        }
        for(let k = this.n - 1; k >= 0; k--)
        {
            let v = b[_rowAt[k]];
            let count = q[at + 1];
            let diag = q[at];
            at += 2;
            for(let i = 0; i < count; i++)
            {
                v -= m[q[at]] * to[q[at + 1]];
                at += 2;
            }
            to[_colAt[k]] = v * m[diag];
        }
    }

    // One backward Euler step of length s, solved by Newton: slower than Try() but it takes any jump. What is faster than s
    // is over at its end. The result is in y.
    Newton(s)
    {
        let nn = this.n;
        let g = 1 / s;
        for(let j = 0; j < this.np; j++) this.p[j] += s * this.dp[j];
        let good = this.Iterate(g);
        for(let j = 0; j < this.np; j++) this.p[j] -= s * this.dp[j];
        for(let i = 0; i < nn; i++) this.xn[i] = this.y[i];
        return good;
    }

    Settle()                    // the start: what can jump does, what stores holds
    {
        this.Refresh();
        if(!this.Newton(1e-13)) return false;
        for(let i = 0; i < this.n; i++) this.x[i] = this.xn[i];
        return true;
    }

    Iterate(g)
    {
        let _cRow = this.cRow;
        let _cCol = this.cCol;
        let _cVal = this.cVal;
        let _op = this.op;
        let _oa = this.oa;
        let _atol = this.atol;
        let _x = this.x;
        let _f = this.f;
        let _val = this.val;
        let _vold = this.vold;
        let _k1 = this.k1;
        let _y = this.y;
        let _r = this.r;
        let _w = this.w;
        let nn = this.n;
        for(let i = 0; i < nn; i++)
        {
            _y[i] = _x[i];
            _w[i] = _x[i];
        }
        for(let i = 0; i < _op.length; i++) if(_op[i] === 7) _vold[i] = 0;
        let first = true;
        for(let it = 0; it < 200; it++)
        {
            this.work += this.lu.length + this.op.length;
            this.limited = false;
            if(first)                                   // diodes start from where they are
            {
                this.Eval(false, false);
                for(let i = 0; i < _op.length; i++) if(_op[i] === 7) _vold[i] = _val[_oa[i]];
                first = false;
            }
            this.Eval(true, true);
            for(let i = 0; i < nn; i++) _r[i] = -_f[i];
            for(let i = 0; i < _cRow.length; i++)
            {
                _r[_cRow[i]] -= g * _cVal[i] * (_y[_cCol[i]] - _w[_cCol[i]]);
            }
            if(!this.Factor(g)) return false;
            this.Solve(_k1);
            let big = 0;
            for(let i = 0; i < nn; i++)
            {
                let d = _k1[i];
                if(!(Math.abs(d) < 1e200)) return false;
                big = Math.max(big, Math.abs(d) / (_atol[i] + this.rtol * Math.abs(_y[i])));
            }
            let scale = it > 40 ? 0.5 : 1.0;
            for(let i = 0; i < nn; i++) _y[i] += scale * _k1[i];
            if(big < 1e-2 && !this.limited) return true;
        }
        return false;
    }

    // One step of length s, tried: xn and its error's norm (above 1: too large).
    Try(s)
    {
        let _cRow = this.cRow;
        let _cCol = this.cCol;
        let _cVal = this.cVal;
        let _atol = this.atol;
        let _p = this.p;
        let _dp = this.dp;
        let _f = this.f;
        let _ft = this.ft;
        let _xn = this.xn;
        let _lp = this.lp;
        let nn = this.n;
        this.work += this.lu.length + 3 * this.op.length;
        let si = 1 / s;
        let xx = this.x;
        let kk1 = this.k1;
        let kk2 = this.k2;
        let kk3 = this.k3;
        let kk4 = this.k4;
        let rr = this.r;
        let yy = this.y;
        for(let i = 0; i < nn; i++) yy[i] = xx[i];
        this.Eval(true, false);
        let moving = this.Moving();
        for(let i = 0; i < nn; i++)
        {
            let s1 = 0;
            if(moving) for(let j = 0; j < this.np; j++) s1 += _lp[i * this.np + j] * _dp[j];
            _ft[i] = s * s1;
        }
        if(!this.Factor(2 * si)) return 1e9;
        for(let i = 0; i < nn; i++) rr[i] = -_f[i] - 0.5 * _ft[i];
        this.Solve(kk1);
        for(let i = 0; i < nn; i++) rr[i] = -_f[i] - 1.5 * _ft[i];
        for(let i = 0; i < _cRow.length; i++) rr[_cRow[i]] += _cVal[i] * 4 * si * kk1[_cCol[i]];
        this.Solve(kk2);
        for(let j = 0; j < this.np; j++) _p[j] += s * _dp[j];       // stages 3 and 4 are at the step's end
        for(let i = 0; i < nn; i++) yy[i] = xx[i] + 2 * kk1[i];
        this.Eval(false, false);
        for(let i = 0; i < nn; i++) rr[i] = -_f[i];
        for(let i = 0; i < _cRow.length; i++) rr[_cRow[i]] += _cVal[i] * si * (kk1[_cCol[i]] - kk2[_cCol[i]]);
        this.Solve(kk3);
        for(let i = 0; i < nn; i++) yy[i] = xx[i] + 2 * kk1[i] + kk3[i];
        this.Eval(false, false);
        for(let i = 0; i < nn; i++) rr[i] = -_f[i];
        for(let i = 0; i < _cRow.length; i++)
        {
            let c = _cCol[i];
            rr[_cRow[i]] += _cVal[i] * si * (kk1[c] - kk2[c] - 8 * kk3[c] / 3);
        }
        this.Solve(kk4);
        for(let j = 0; j < this.np; j++) _p[j] -= s * _dp[j];
        let err = 0;
        for(let i = 0; i < nn; i++)
        {
            let v = xx[i] + 2 * kk1[i] + kk3[i] + kk4[i];
            _xn[i] = v;
            let e = Math.abs(kk4[i]) / (_atol[i] + this.rtol * Math.max(Math.abs(xx[i]), Math.abs(v)));
            if(!(e < 1e200)) return 1e9;
            if(e > err) err = e;
        }
        return err;
    }

    // One accepted step, to `until` at most. Counted in the results and in the period being recorded.
    Step(until, most)
    {
        let _atol = this.atol;
        let _x = this.x;
        let _p = this.p;
        let _dp = this.dp;
        let _xn = this.xn;
        let _lo = this.lo;
        let _hi = this.hi;
        let _area = this.area;
        let nn = this.n;
        let left = until - this.t;
        let s = Math.min(this.h, most);
        let cut = false;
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
        for(let tries = 0; tries < 60; tries++)
        {
            let err = 0;
            let newton = this.jump || s <= this.floor;
            if(newton) err = this.Newton(s) ? 0.2 : 1e9;
            else err = this.Try(s);
            this.jump = false;
            let grow = Math.min(5.0, Math.max(0.1, 0.85 / Math.exp(Math.log(Math.max(err, 1e-9)) / 3)));
            if(err <= 1)
            {
                this.steps++;
                this.squared = newton;
                this.lastStep = s;
                let half = s / 2;
                let big = 0;             // what is still to come at this rate, in tolerances
                for(let i = 0; i < nn; i++)
                {
                    let v = _xn[i];
                    let was = _x[i];
                    if(v < _lo[i]) _lo[i] = v;
                    if(v > _hi[i]) _hi[i] = v;
                    _area[i] += newton ? s * v : half * (v + was);
                    big = Math.max(big, Math.abs(v - was) / _atol[i] * Math.max(this.slowest, 1.0));
                    if(!(Math.abs(v) < 1e9)) this.failed = true;        // blocks that drive each other apart
                    _x[i] = v;
                }
                this.tArea += s;
                for(let j = 0; j < this.np; j++) _p[j] += s * _dp[j];
                this.t = cut ? until : this.t + s;
                if(cut && !newton) grow = Math.min(1e3, 0.85 / Math.exp(Math.log(Math.max(err, 1e-9)) / 3));     // cut short: as far as its error allows
                this.h = grow * s;
                if(this.period === 0 && !this.Moving() && this.h > 0.05 && big < 0.1 * s) this.asleep = true;
                return;
            }
            this.refused++;
            cut = false;
            s = newton ? s / 4 : Math.max(s * grow, this.floor);
            if(s < 1e-15) break;
        }
        this.failed = true;
        this.t = until;
    }

    Moving()
    {
        for(let j = 0; j < this.np; j++) if(this.dp[j] !== 0) return true;
        return false;
    }

    ResetStats()                // from the next advance on
    {
        this.takenAll = true;
    }

    BeginStats()
    {
        this.takenAll = false;
        for(let i = 0; i < this.n; i++)
        {
            this.lo[i] = this.leaping ? this.w[i] : this.x[i];
            this.hi[i] = this.lo[i];
            this.area[i] = 0;
        }
        this.tArea = 0;
    }

    // -- PWM leaps: after periods with changes d2, then d1, the m-th from now adds d1 + m (d1 - d2)
    Shift(i, m)
    {
        return m * this.d1[i] + m * (m + 1) / 2 * (this.d1[i] - this.d2[i]);
    }

    LeapState(at, to)
    {
        let _orbitT = this.orbitT;
        let _orbitX = this.orbitX;
        let _d1 = this.d1;
        let m = Math.floor((at - this.leapAt) / this.period + 1e-9);
        let phase = at - this.leapAt - m * this.period;
        if(phase < 1e-9 * this.period) phase = 0;           // just before the edge there
        let k = 1;
        while(k < this.orbitN - 1 && _orbitT[k] < phase) k++;
        let t0 = _orbitT[k - 1];
        let t1 = _orbitT[k];
        let z = t1 > t0 ? Math.min(1.0, Math.max(0.0, (phase - t0) / (t1 - t0))) : 0;
        for(let i = 0; i < this.n; i++)
        {
            let v0 = _orbitX[(k - 1) * this.n + i];
            let v1 = _orbitX[k * this.n + i];
            to[i] = v0 + z * (v1 - v0) + _d1[i] + this.Shift(i, m);
        }
    }

    // Results over [from, to] inside a leap, from the recorded period.
    LeapStats(from, to)
    {
        let _w = this.w;
        let _lo = this.lo;
        let _hi = this.hi;
        let _area = this.area;
        let _orbitX = this.orbitX;
        let _d1 = this.d1;
        let _meanWas = this.meanWas;
        let m0 = (from - this.leapAt) / this.period;
        let m1 = (to - this.leapAt) / this.period;
        let span = to - from;
        let whole = m1 - m0 >= 1 - 1e-6;
        for(let i = 0; i < this.n; i++)
        {
            let s0 = _d1[i] + this.Shift(i, Math.max(0.0, m0 - 0.5));
            let s1 = _d1[i] + this.Shift(i, Math.max(0.0, m1 - 0.5));
            let low = 1e300;
            let high = -1e300;
            for(let k = 0; k < this.orbitN; k++)
            {
                let v = _orbitX[k * this.n + i];
                if(v < low) low = v;
                if(v > high) high = v;
            }
            if(whole)
            {
                _lo[i] = Math.min(_lo[i], low + Math.min(s0, s1));
                _hi[i] = Math.max(_hi[i], high + Math.max(s0, s1));
            }
            let turns = Math.floor(m1 + 1e-9) - Math.floor(m0 + 1e-9);
            let part = this.OrbitArea(i, (m1 + 1e-9 - Math.floor(m1 + 1e-9)) * this.period)
                - this.OrbitArea(i, (m0 + 1e-9 - Math.floor(m0 + 1e-9)) * this.period);
            _area[i] += turns * this.period * _meanWas[i] + part + span * (s0 + s1) / 2;
        }
        this.tArea += span;
        if(!whole)
        {
            let at = from;
            for(let k = 0; k < 24; k++)
            {
                at += span / 24;
                this.LeapState(at, _w);
                for(let i = 0; i < this.n; i++)
                {
                    if(_w[i] < _lo[i]) _lo[i] = _w[i];
                    if(_w[i] > _hi[i]) _hi[i] = _w[i];
                }
            }
        }
    }

    EndLeap()                   // back to equations at t: an input, a port or the leap's end
    {
        if(!this.leaping) return;
        this.LeapState(this.t, this.w);
        for(let i = 0; i < this.n; i++) this.x[i] = this.w[i];
        this.leaping = false;
    }

    Record(phase)
    {
        if(this.orbitN >= 599)
        {
            this.orbitOn = false;
            return;
        }
        this.orbitT[this.orbitN] = phase;
        for(let i = 0; i < this.n; i++) this.orbitX[this.orbitN * this.n + i] = this.x[i];
        this.orbitN++;
    }

    StartPeriod()
    {
        this.orbitN = 0;
        this.orbitOn = true;
        this.pStart = this.t;
        for(let i = 0; i < this.n; i++) this.xs[i] = this.x[i];
        this.Record(0);
    }

    OrbitArea(i, phase)    // of the recorded period, up to a phase
    {
        let at = this.orbitT;
        let xx = this.orbitX;
        let nn = this.n;
        let sum = 0;
        for(let k = 1; k < this.orbitN; k++)
        {
            let t0 = at[k - 1];
            let t1 = at[k];
            let v0 = xx[(k - 1) * nn + i];
            let v1 = xx[k * nn + i];
            if(t1 > phase)
            {
                let z = (phase - t0) / (t1 - t0);
                return sum + (phase - t0) * (v0 + z * (v1 - v0) / 2);
            }
            sum += (t1 - t0) * (v0 + v1) / 2;
        }
        return sum;
    }

    PeriodMean(i)
    {
        let _orbitT = this.orbitT;
        let _orbitX = this.orbitX;
        let sum = 0;
        for(let k = 1; k < this.orbitN; k++)
        {
            sum += (_orbitT[k] - _orbitT[k - 1]) * (_orbitX[k * this.n + i] + _orbitX[(k - 1) * this.n + i]) / 2;
        }
        return sum / this.period;
    }

    // A recorded period has ended: how many of the next can be leapt over.
    EndPeriod(leapTol)
    {
        let _atol = this.atol;
        let _mem = this.mem;
        let _x = this.x;
        let _xs = this.xs;
        let _d1 = this.d1;
        let _meanWas = this.meanWas;
        let _d2 = this.d2;
        let _predicted = this.predicted;
        let ratio = 0;                   // of the second difference, in errors of one
        let off = 0;
        let most = 0;                    // of what a period adds
        for(let i = 0; i < this.n; i++)
        {
            let unit = _atol[i] + this.rtol * Math.abs(_x[i]);
            _d2[i] = _d1[i];
            let mean = this.PeriodMean(i);
            _d1[i] = mean - _meanWas[i];
            _meanWas[i] = mean;
            let turn = Math.abs(_d1[i] - this.stepWas[i]);
            this.stepWas[i] = _d1[i];
            if(_mem[i] < this.period / 2)                       // set anew in every period: its mean says how it moves
            {
                _d2[i] = _d1[i];
                if(this.seen[i] === 1)
                {
                    ratio = Math.max(ratio, turn / (3 * unit));
                    if(turn > unit) most = Math.max(most, turn / unit);
                else if(2 * turn < Math.abs(_d1[i])) most = Math.max(most, Math.abs(_d1[i]) / unit);      // adrift, as with every switch off
                }
                continue;
            }
            _d1[i] = _x[i] - _xs[i];
            most = Math.max(most, Math.abs(_d1[i]) / unit);
            ratio = Math.max(ratio, Math.abs(_d1[i] - _d2[i]) / unit);
            if(this.checkLeap && this.dSeen === 1) off = Math.max(off, Math.abs(_d1[i] - _predicted[i]) * this.leapM / unit);
        }
        if(this.checkLeap && this.dSeen === 1)       // the second period after a leap: the first one still feels the landing
        {
            this.checkLeap = false;
            if(off > this.leapErr) this.leapErr = off;
            if(off > leapTol) this.leapMax = Math.max(3.0, Math.floor(this.leapM / 2));
            else if(off < leapTol / 4) this.leapMax = Math.min(1e6, this.leapMax * 3);
        }
        else if(!this.checkLeap && this.leapMax < 20) this.leapMax = this.leapMax + 1;
        this.dSeen++;
        if(this.dSeen < 3 || !this.orbitOn) return;
        let m = Math.floor(Math.min(this.leapMax, Math.sqrt(2 * 2 * leapTol / Math.max(ratio, 1e-12))));
        let still = Math.min(1e6, Math.floor(0.2 * leapTol / Math.max(most, 1e-12)));
        if(still > m && still >= 3)             // next to nothing moves: straight on, for the second difference is only noise
        {
            m = still;
            for(let i = 0; i < this.n; i++)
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
        for(let i = 0; i < this.n; i++)
        {
            _predicted[i] = _d1[i] + (m + 2) * (_d1[i] - _d2[i]);
            this.w[i] = _x[i];
        }
    }
}

// The blocks together, with their inputs. Time runs in Advance(); inputs change between two advances, or at times given ahead.
export class BakedModel
{
    blocks;
    nIn;                 // inputs
    level;          // each input's level, or its PWM
    hz;             // 0: a level
    duty;
    since;          // when the PWM started
    lkFromBlock;       // links: a block's unknown that is another's port
    lkFromVar;
    lkToBlock;
    lkToPort;
    lkTol;          // a change that wakes the other block
    lkCurrent;         // 1: a current, 0: a voltage. Links to one port stand together: they add up
    t;
    leapTol;
    mostWork;         // of the blocks since ResetWork: a model that needs more has gone wrong, and stops
    evT;            // changes given ahead: when, which input, its level
    evIn;
    evV;
    evN;
    noLeaps;             // 1: this circuit's PWM periods are all followed
    leapsAllowed;
    afresh;             // a changed PWM starts at a rising edge, as cosim_spice.py's do: for comparisons
    round;            // the next round's length

    Prepare()
    {
        this.level = new Float64Array(this.nIn);
        this.hz = new Float64Array(this.nIn);
        this.duty = new Float64Array(this.nIn);
        this.since = new Float64Array(this.nIn);
        this.evT = new Float64Array(4096);
        this.evIn = new Int32Array(4096);
        this.evV = new Float64Array(4096);
        this.evN = 0;
        this.t = 0;
        this.leapTol = 0.5;
        this.mostWork = 1e300;
        this.leapsAllowed = this.noLeaps === 0;
        this.round = 2e-6;
        for(let b = 0; b < this.blocks.length; b++) this.blocks[b].Prepare();
    }

    // The operating point for the inputs as they are: every block settled, over and over until the ports agree, then time
    // until nothing moves.
    Start(levels)
    {
        for(let i = 0; i < this.nIn; i++) this.level[i] = levels[i];
        for(let b = 0; b < this.blocks.length; b++)
        {
            let k = this.blocks[b];
            for(let i = 0; i < k.nu; i++) k.u[i] = this.level[k.inputs[i]];
            k.Refresh();
        }
        let good = true;
        let span = 1e-6;
        for(let round = 0; round < 60 && good; round++)
        {
            let end = this.t + span;
            for(let b = 0; b < this.blocks.length; b++)
            {
                let k = this.blocks[b];
                k.asleep = false;
                if(round === 0) good = good && k.Settle();
            }
            this.Advance(end);
            if(this.Failed()) return false;
            span = Math.min(span * 2, 20.0);
            let still = true;
            for(let b = 0; b < this.blocks.length; b++)
            {
                if(!this.blocks[b].asleep) still = false;
                if(this.blocks[b].failed) good = false;
            }
            if(still && round > 30) break;
        }
        this.t = 0;
        for(let b = 0; b < this.blocks.length; b++)
        {
            let k = this.blocks[b];
            k.t = 0;
            k.steps = 0;
            k.refused = 0;
            k.evals = 0;
            k.asleep = false;
            for(let j = 0; j < k.np; j++) k.dp[j] = 0;
            k.ResetStats();
        }
        return good;
    }

    // An unknown's last value, minimum, maximum and mean since ResetStats
    Take(block, i)
    {
        let k = this.blocks[block];
        let got = new Float64Array(4);
        got[0] = k.leaping ? k.w[i] : k.x[i];
        got[1] = Math.min(k.lo[i], got[0]);
        got[2] = Math.max(k.hi[i], got[0]);
        got[3] = k.tArea > 0 ? k.area[i] / k.tArea : got[0];
        return got;
    }

    LevelAt(i, at)
    {
        if(this.hz[i] <= 0) return this.level[i];
        let turns = (at + 2e-11 - this.since[i]) * this.hz[i];
        let phase = turns - Math.floor(turns);
        return phase < this.duty[i] ? 1.0 : 0.0;
    }

    // the next edge of input i after `at`
    Edge(i, at)
    {
        let turns = (at + 2e-11 - this.since[i]) * this.hz[i];
        let whole = Math.floor(turns);
        let phase = turns - whole;
        return this.since[i] + (phase < this.duty[i] ? whole + this.duty[i] : whole + 1) / this.hz[i];
    }

    SetLevel(i, v)
    {
        if(this.hz[i] <= 0 && this.level[i] === v) return;
        this.level[i] = v;
        this.hz[i] = 0;
        this.Changed(i);
    }

    SetPwm(i, f, d)
    {
        if(d <= 0 || d >= 1)
        {
            this.SetLevel(i, d >= 1 ? 1.0 : 0.0);
            return;
        }
        if(this.hz[i] === f && this.duty[i] === d) return;
        let start = this.t;
        if(this.hz[i] === f && !this.afresh) start = this.since[i] + Math.floor((this.t - this.since[i]) * f) / f;      // the counter runs on
        for(let j = 0; j < this.nIn && this.hz[i] !== f && !this.afresh; j++)   // channels of one timer count together
        {
            if(j !== i && this.hz[j] === f) start = this.since[j] + Math.floor((this.t - this.since[j]) * f) / f;
        }
        this.hz[i] = f;
        this.duty[i] = d;
        this.since[i] = start;
        this.Changed(i);
    }

    // `v` for input i at time `at`, which is still to come
    Later(at, i, v)
    {
        if(this.evN >= 4095) return;
        let k = this.evN;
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

    Cancel(i)       // what was given ahead for input i
    {
        let left = 0;
        for(let k = 0; k < this.evN; k++)
        {
            if(this.evIn[k] === i) continue;
            this.evT[left] = this.evT[k];
            this.evIn[left] = this.evIn[k];
            this.evV[left] = this.evV[k];
            left++;
        }
        this.evN = left;
    }

    Changed(i)
    {
        this.round = 2e-6;
        for(let b = 0; b < this.blocks.length; b++)
        {
            let k = this.blocks[b];
            for(let j = 0; j < k.nu; j++)
            {
                if(k.inputs[j] !== i) continue;
                k.EndLeap();
                k.asleep = false;
                k.dSeen = 0;
                k.checkLeap = false;
                k.leapMax = 8;
                k.orbitOn = false;
                k.period = 0;
                let f = 0;
                let same = true;
                for(let m = 0; m < k.nu; m++)
                {
                    let g = this.hz[k.inputs[m]];
                    if(g <= 0) continue;
                    f = Math.max(f, g);
                }
                for(let m = 0; m < k.nu; m++)               // one much slower is no part of the period: its edges end a leap
                {
                    let g = this.hz[k.inputs[m]];
                    if(g > f / 20 && g !== f) same = false;
                }
                if(f > 0) k.period = 1 / f;
                if(f > 0 && !same) k.period = -1 / f;               // several, not in step: no leaps
                this.Inputs(k);
                break;
            }
        }
    }

    // the next edge, from `at` on, of a PWM much slower than the block's period
    SlowEdge(k, at)
    {
        let next = 1e300;
        for(let j = 0; j < k.nu; j++)
        {
            let f = this.hz[k.inputs[j]];
            if(f > 0 && f * k.period < 0.5) next = Math.min(next, this.Edge(k.inputs[j], at));
        }
        return next;
    }

    // The block's inputs as they are just after its time; settled if one stepped.
    Inputs(k)
    {
        let stepped = false;
        for(let j = 0; j < k.nu; j++)
        {
            let v = this.LevelAt(k.inputs[j], k.t);
            if(v !== k.u[j])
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

    Advance(until)
    {
        while(this.evN > 0 && this.evT[0] <= until)
        {
            let at = Math.max(this.evT[0], this.t);
            let i = this.evIn[0];
            let v = this.evV[0];
            this.evN--;
            for(let k = 0; k < this.evN; k++)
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
    Until(until)
    {
        while(this.t < until)
        {
            let to = this.t + this.round;
            if(this.blocks.length === 1 || this.lkToBlock.length === 0 || to > until - this.round / 2) to = until;
            this.round = this.round * 2;
            this.Blocks(to);
        }
    }

    ResetWork(most)
    {
        this.mostWork = most;
        for(let b = 0; b < this.blocks.length; b++) this.blocks[b].work = 0;
    }

    Failed()
    {
        let sum = 0;
        let bad = false;
        for(let b = 0; b < this.blocks.length; b++)
        {
            sum += this.blocks[b].work;
            if(this.blocks[b].failed) bad = true;
        }
        if(sum > this.mostWork) for(let b = 0; b < this.blocks.length; b++) this.blocks[b].failed = true;
        return bad || sum > this.mostWork;
    }

    Blocks(until)
    {
        let span = until - this.t;
        if(this.Failed())
        {
            this.t = until;
            return;
        }
        for(let b = 0; b < this.blocks.length; b++)
        {
            let k = this.blocks[b];
            for(let j = 0; j < k.np; j++) k.dp[j] = 0;
            if(k.takenAll) k.BeginStats();
        }
        let sum = 0;
        for(let l = 0; l < this.lkToBlock.length; l++)
        {
            let from = this.blocks[this.lkFromBlock[l]];
            let to = this.blocks[this.lkToBlock[l]];
            let i = this.lkFromVar[l];
            let mean = this.lkCurrent[l] === 1 || from.period !== 0;         // of what a PWM shakes, the mean goes over
            sum += mean ? from.meanOf[i] : from.x[i];
            if(l + 1 < this.lkToBlock.length && this.lkToBlock[l + 1] === this.lkToBlock[l] && this.lkToPort[l + 1] === this.lkToPort[l]) continue;
            let v = sum;                 // the currents taken from one net come as one
            sum = 0;
            let port = this.lkToPort[l];
            let off = Math.abs(v - to.p[port]);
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
        for(let b = 0; b < this.blocks.length; b++) this.One(this.blocks[b], until);
        this.t = until;
    }

    One(k, until)
    {
        let t0 = k.t;
        for(let i = 0; i < k.n; i++) k.areaWas[i] = k.area[i];
        let pwm = Math.abs(k.period);
        let most0 = k.steps + 20000;                                // a block that needs more has gone wrong
        while(k.t < until && !k.failed)
        {
            if(k.steps > most0) k.failed = true;
            if(k.asleep)
            {
                let s = until - k.t;
                for(let i = 0; i < k.n; i++) k.area[i] += s * k.x[i];
                k.tArea += s;
                k.t = until;
                break;
            }
            if(k.leaping)
            {
                let end = k.leapAt + k.leapM * k.period;
                let slow = this.SlowEdge(k, k.t);
                let to = Math.min(until, Math.min(end, slow));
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
            let stop = until;
            let edge = 1e300;
            if(pwm > 0)
            {
                for(let j = 0; j < k.nu; j++) if(this.hz[k.inputs[j]] > 0) edge = Math.min(edge, this.Edge(k.inputs[j], k.t));
                if(k.period > 0 && !k.orbitOn && this.leapsAllowed) k.StartPeriod();
                if(k.orbitOn) stop = Math.min(stop, k.pStart + k.period);
            }
            stop = Math.min(stop, edge);
            let slows = k.orbitOn && this.SlowEdge(k, k.t) <= stop;
            let most = k.orbitOn ? k.period / 16 : 1e300;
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
            if(k.asleep || pwm === 0) continue;
            let ends = k.orbitOn && k.t >= k.pStart + k.period - 1e-11;
            if(ends) k.EndPeriod(this.leapTol);
            if(k.leaping) continue;                                 // the edge here comes after the leap
            if(this.Inputs(k) && k.orbitOn) k.Record(k.t - k.pStart);
            if(ends) k.StartPeriod();
        }
        let all = until - t0;
        for(let i = 0; i < k.n; i++) k.meanOf[i] = (k.area[i] - k.areaWas[i]) / all;
    }
}
