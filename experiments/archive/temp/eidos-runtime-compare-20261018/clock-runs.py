from bench import *
for mode in ["file","db"]:
 for size in [1000,10000]:
  for rep in range(1,4):run("go",mode,size,2000000,rep,True,"clock")
for rep in range(1,6):
 for lang in ['cs','go']:
  for variant in (['default','no-gc'] if rep%2 else ['no-gc','default']):run(lang,'file',10000,1000000,rep,True,variant)
