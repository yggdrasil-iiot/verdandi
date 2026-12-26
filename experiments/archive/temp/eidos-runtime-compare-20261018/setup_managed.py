from pathlib import Path
g=Path(r'<legacy-temp>\eidos-runtime-compare-20261018')
cs=(g/'cs/Program.cs').read_text(encoding='utf-8-sig');a=cs.index(' static void Collect(');b=cs.index(' static void Worker(',a);cs=cs[:a]+(g/'collect-cs.txt').read_text(encoding='utf-8-sig')+'\n'+cs[b:];(g/'cs/Program.cs').write_text(cs)
go=(g/'go/main.go').read_text(encoding='utf-8-sig');a=go.index('func collect(');b=go.index('func worker(',a);go=go[:a]+(g/'collect-go.txt').read_text(encoding='utf-8-sig')+'\n'+go[b:];go=go.replace('"runtime";','"runtime";"runtime/metrics";"runtime/trace";');(g/'go/main.go').write_text(go)
r=(g/'rust/src/main.rs').read_text(encoding='utf-8-sig').replace('Arg::Int(n),','Arg::Int(n as i64),');(g/'rust/src/main.rs').write_text(r)

