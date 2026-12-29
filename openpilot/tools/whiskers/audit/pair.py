#!/usr/bin/env python3
"""pair.py NAME: for every run in ro/NAME (files VERSION-ROUTE-MINUTE-SECOND-in|out.npz, out: the sign was taken out of the map): speed on the way to the stop, at
the place, the lowest, the hardest braking and where braking begins."""
import glob,sys,json,numpy as np, measure as M
truth={(p[0],int(p[1].split(":")[0]),int(float(p[1].split(":")[1]))):float(p[1].split(":")[1]) for p in json.load(open("truth.json"))["places"]}
D={}
for f in sorted(glob.glob(f"ro/{sys.argv[1]}/*.npz"), key=lambda f:f.split("/")[-1].split("-")[1:]+[f]):
  z=np.load(f,allow_pickle=True); v,r,m,s,w=f.split("/")[-1][:-4].split("-"); D.setdefault(r,M.load("x",r)); d=D[r]
  sec=truth[(r,int(m),int(s))]; S0=float(d["dist"][np.flatnonzero((d["minute"]==int(m))&(np.abs(d["second"]-sec)<.06))[0]])
  S,V,A=z["S"].astype(float)-S0,z["v"]*2.237,z["a"]; at=lambda x:V[min(int(np.searchsorted(S,x)),len(V)-1)] if S[-1]>x else np.nan
  near=(S>-160)&(S<8); b=np.flatnonzero(near&(A<-.5)); reach=S[-1]>-1
  start=lambda lim:(lambda k:-S[k[0]] if len(k) else 0)(np.flatnonzero(near&(A<lim)))
  push=z["push"].astype(float); gpu="CUDA" in open(f[:-4]+".log").read()
  low=int(np.argmin(np.where(near,V,99)))
  print(f"{r[-1]} {m}:{s} sign {'in the map as it is' if w=='in' else 'TAKEN OUT':19} {v}: at 120/80/40 m {at(-120):4.1f} {at(-80):4.1f} {at(-40):4.1f} mph; at the line {at(0):4.1f}; lowest {V[low]:4.1f} at {S[low]:+.1f} m; hardest {A[near].min():+.2f}; brakes >0.5 from {start(-.5):3.0f} m, >1 from {start(-1.):3.0f} m; push {push[S>-300].sum()*.05:.1f} s; {'GPU' if gpu else 'CPU'}")
