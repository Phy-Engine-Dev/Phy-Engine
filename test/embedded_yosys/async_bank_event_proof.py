#!/usr/bin/env python3
"""Exhaustive gate-event proof of the shared asynchronous-reset validity bank.

Implementation: include/phy_engine/phy_lab_wrapper/async_reset.h (bank_core).
Physical sequential contracts: model/models/digital/combinational/{d_ff,jk_ff}.h.
JK J=K=1 toggles the phase on each real clock edge; a constant-one DFF,
clocked by active reset, records the first reset permanently. Both start at Q=0.
ACK is transparent only during raw reset. VALID is reset-dominant SR storage.

Every enabled gate update and required FF publication may occur in any order.
All reachable quiescent completions must have the required VALID value. The
checks include delayed active-low reset normalization, coincident reset/clock,
release without clock, repeated resets/clocks, and initial X feedback with a
cold active or inactive clock. X uses ordinary four-state Boolean propagation,
not a don\'t-care substitution. Subsequent events start from a settled state.

This proves the bank control circuit. Native/SAV waveform regressions separately
verify data/enable mapping, kernel delta publication, and downstream FF sampling.
Run this script in the existing SSH Linux cgroup along with those regressions.
"""

from collections import deque
X=2
def NOT(a):return X if a==X else 1-a
def AND(a,b):return 0 if a==0 or b==0 else 1 if a==1 and b==1 else X
def OR(a,b):return 1 if a==1 or b==1 else 0 if a==0 and b==0 else X
def XOR(a,b):return X if a==X or b==X else a^b
def NOR(a,b):return NOT(OR(a,b))
T,S,B,A,AB,W,VS,V,VB,R,H,START,COMB,PC,PH=range(15)

def stable(t,a,v,active,seen):
 assert seen or (not active and v)
 assert not active or (a==t and not v and seen)
 assert active or v or t==a
 s=active&t;b=active&(1-t);w=t^a;start=1-seen;comb=w|start;vs=comb&(1-active)
 return (t,s,b,a,1-a,w,vs,v,1-v,active,seen,start,comb,0,0)

def proof(old,active,clock,negative,seen_event=False,expected=None,init_seen=False,cold_t=None):
 initial=list(old);initial[PC]=int(clock or cold_t is not None);initial[PH]=int(seen_event or init_seen);initial=tuple(initial)
 def formula(s):
  reset=s[R] if negative else active
  return {S:AND(active,s[T]),B:AND(active,NOT(s[T])),A:NOR(s[B],s[AB]),
    AB:NOR(s[S],s[A]),W:XOR(s[T],s[A]),VS:AND(s[COMB],1-active),
    V:NOR(reset,s[VB]),VB:NOR(s[VS],s[V]),R:active,
    START:NOT(s[H]),COMB:OR(s[W],s[START])}
 pending=deque([initial]);visited={initial};parents={};terminal=[]
 while pending:
  state=pending.popleft();choices=[]
  if state[PC]:choices.append((T,NOT(state[T]) if cold_t is None else cold_t,'clock'))
  if state[PH] and (not negative or not active or state[R]==1):
   choices.append((H,1 if active else 0,'seen'))
  for idx,value in formula(state).items():
   if state[idx]!=value:choices.append((idx,value,str(idx)))
  if not choices:terminal.append(state)
  for idx,value,label in choices:
   next_state=list(state);next_state[idx]=value
   if label=='clock':next_state[PC]=0
   if label=='seen':next_state[PH]=0
   next_state=tuple(next_state)
   if next_state not in visited:
    visited.add(next_state);pending.append(next_state);parents[next_state]=(state,label)
 target=expected if expected is not None else (0 if active else int(not old[H] or old[V] or clock))
 for final in terminal:
  if final[V]!=target or final[VB]!=NOT(target):
   path=[];current=final
   while current!=initial:
    previous,label=parents[current];path.append(label);current=previous
   raise AssertionError((old,active,clock,negative,final,list(reversed(path))))
 assert terminal
 return len(visited),len(terminal)

traces=states=ends=0
for negative in (0,1):
 for oldactive in (0,1):
  for seen in (0,1):
   for t in (0,1):
    for a in (0,1):
     for v in (0,1):
      if not seen and (oldactive or not v):continue
      if oldactive and (a!=t or v or not seen):continue
      if not oldactive and not v and a!=t:continue
      old=stable(t,a,v,oldactive,seen)
      for active in (0,1):
       for clock in (0,1):
        n,k=proof(old,active,clock,negative,seen_event=not seen and active)
        traces+=1;states+=n;ends+=k
print(f'PASS: {traces} settled-history atomic transitions, {states} gate-event states, {ends} stable completions')
for negative in (0,1):
 for active in (0,1):
  for clock in (0,1):
   initial=list(stable(0,0,1,0,0))
   for index in (T,A,AB,W,VS,V,VB,R,H,START,COMB):initial[index]=X
   n,k=proof(tuple(initial),active,clock,negative,expected=0 if active else 1,init_seen=True,cold_t=clock)
   print(f'PASS cold-X startup polarity={negative} reset={active} initial-active-clock={clock}: {n} states/{k} completions')

# Before the first reset, ACK may remain X across any number of clocks.
# The sticky reset observer remains zero, so startup must keep VALID known1.
unknown_states=0
for negative in (0,1):
 for t in (0,1):
  for active in (0,1):
   for clock in (0,1):
    initial=list(stable(t,0,1,0,0))
    initial[A]=initial[AB]=initial[W]=X
    n,k=proof(tuple(initial),active,clock,negative,seen_event=bool(active),expected=0 if active else 1)
    unknown_states+=n
print(f'PASS: 16 unreset-X-ACK transitions, {unknown_states} gate-event states')

