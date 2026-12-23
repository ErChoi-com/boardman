T = {}
def reg(n, k):
    if n in T: raise ValueError("twice")
    T[n] = k
reg("a", 3)
def f():
    return T["a"]
