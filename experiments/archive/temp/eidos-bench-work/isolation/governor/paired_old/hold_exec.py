import os,signal,sys
os.kill(os.getpid(),signal.SIGSTOP)
os.execv(sys.argv[1],sys.argv[1:])

