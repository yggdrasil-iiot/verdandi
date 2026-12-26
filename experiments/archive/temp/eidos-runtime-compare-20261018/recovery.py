from bench import *
report=[]
for mode in ['file','db']:
 for lang in ['rust','go','cs']:
  first=run(lang,mode,1000,300000,90,True,'fault',True)
  store=D/(first['label']+'.sqlite');c=sqlite3.connect(store);n,bid,pos=c.execute('select coalesce(sum(n),0),coalesce(max(id),0),coalesce(max(position),0) from batches').fetchone();cursor=c.execute('select position from cursor').fetchone()[0];ok=c.execute('pragma integrity_check').fetchone()[0];c.close();assert n==19000 and bid==19 and cursor==pos and ok=='ok'
  second=run(lang,mode,1000,300000,91,True,'resume',False,str(store))
  ready=json.loads((RUN/second['label']/'stdout.jsonl').read_text().splitlines()[0]);assert ready['position']==cursor;assert second['done']['rows']==281000
  report.append({'lang':lang,'mode':mode,'committed_before_kill':n,'cursor_before_kill':cursor,'resumed_from':ready['position'],'remaining_rows_read':second['done']['rows'],'validation':second['validation']})
(R/'recovery-results.json').write_text(json.dumps(report,indent=2));print('all 6 crash/resume cases passed')
