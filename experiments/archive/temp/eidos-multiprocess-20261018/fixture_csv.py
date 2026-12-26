import hashlib,argparse
from pathlib import Path
EXPECTED='0e748dfea1db7dfe8a98296f5d545ab5132c5fb58a3345a65db7603cbdc858b1'
p=argparse.ArgumentParser();p.add_argument('--output');a=p.parse_args();f=Path(a.output).open('wb') if a.output else None;h=hashlib.sha256();size=0
try:
 for start in range(1,2000001,10000):
  b=''.join(f'{i},{i%97},{i%10000}\n' for i in range(start,min(start+10000,2000001))).encode();h.update(b);size+=len(b)
  if f:f.write(b)
finally:
 if f:f.close()
assert h.hexdigest()==EXPECTED and size==30460707
print(size,h.hexdigest())
