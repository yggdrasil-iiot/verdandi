package control

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestRecoveryRebuildsReservationsAndFencesAdmission(t *testing.T) {
	path := filepath.Join(t.TempDir(), "audit.jsonl")
	cap := Resources{384, 800, 4096, 2}
	c, e := New(path, cap, nil)
	if e != nil {
		t.Fatal(e)
	}
	healthy(c)
	old := Request{"finished", "compute", Resources{192, 400, 2048, 1}}
	pending := Request{"pending", "compute", Resources{192, 400, 2048, 1}}
	c.Admit(old)
	c.Admit(pending)
	c.Close()
	recovered, e := NewRecover(path, cap, nil)
	if e != nil {
		t.Fatal(e)
	}
	if !recovered.Reconciling || recovered.Used.MemoryMiB != 384 || recovered.Admit(pending).Reason != "RECONCILING" {
		t.Fatal(recovered.Status())
	}
	if recovered.Credit("startup")["allowed"] != false {
		t.Fatal("permit granted before reconciliation")
	}
	if e = recovered.Reconcile([]Request{pending}); e != nil {
		t.Fatal(e)
	}
	if recovered.Used != pending.Resources || recovered.Admitted != 2 || recovered.Status()["mode"] != "PAUSED" {
		t.Fatal(recovered.Status())
	}
	recovered.Close()
	again, e := NewRecover(path, cap, nil)
	if e != nil {
		t.Fatal(e)
	}
	defer again.Close()
	if len(again.Active) != 1 || again.Used != pending.Resources {
		t.Fatal(again.Status())
	}
	if e = again.Reconcile(nil); e != nil || again.Used != (Resources{}) {
		t.Fatal("terminal task leaked resources", again.Status(), e)
	}
}
func TestRecoveryRepairsOnlyTornTail(t *testing.T) {
	path := filepath.Join(t.TempDir(), "audit.jsonl")
	cap := Resources{384, 800, 4096, 2}
	c, e := New(path, cap, nil)
	if e != nil {
		t.Fatal(e)
	}
	c.Close()
	f, e := os.OpenFile(path, os.O_APPEND|os.O_WRONLY, 0600)
	if e != nil {
		t.Fatal(e)
	}
	f.WriteString(`{"sequence":2,"type":"ADMISSION_ADMITTED"`)
	f.Close()
	recovered, e := NewRecover(path, cap, nil)
	if e != nil {
		t.Fatal(e)
	}
	if e = recovered.Reconcile(nil); e != nil {
		t.Fatal(e)
	}
	recovered.Close()
	data, _ := os.ReadFile(path)
	for i, line := range bytesLines(data) {
		var entry recoveredAudit
		if json.Unmarshal(line, &entry) != nil || entry.Sequence != uint64(i+1) {
			t.Fatal("non-contiguous repaired journal")
		}
	}
	tails, _ := filepath.Glob(path + ".torn-*")
	if len(tails) != 1 {
		t.Fatal("torn evidence was not preserved")
	}
	broken := filepath.Join(t.TempDir(), "broken.jsonl")
	os.WriteFile(broken, []byte("{}\n"), 0600)
	if _, e := NewRecover(broken, cap, nil); e == nil {
		t.Fatal("malformed interior was silently repaired")
	}
}
func TestRecoveryRejectsDuplicateOrOverBudgetReservations(t *testing.T) {
	path := filepath.Join(t.TempDir(), "audit.jsonl")
	cap := Resources{192, 400, 2048, 1}
	c, e := NewRecover(path, cap, nil)
	if e != nil {
		t.Fatal(e)
	}
	defer c.Close()
	r := Request{"a", "compute", cap}
	if c.Reconcile([]Request{r, r}) == nil || !c.Reconciling {
		t.Fatal("duplicate reconciliation accepted")
	}
	other := r
	other.ID = "b"
	if c.Reconcile([]Request{r, other}) == nil || !c.Reconciling {
		t.Fatal("over-budget reconstruction accepted")
	}
	if e = c.Reconcile([]Request{r}); e != nil || c.Used != cap {
		t.Fatal(e, c.Status())
	}
}
