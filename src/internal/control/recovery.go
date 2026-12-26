package control

import (
	"bufio"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"time"
)

type recoveredAudit struct {
	Sequence uint64          `json:"sequence"`
	Type     string          `json:"type"`
	Data     json.RawMessage `json:"data"`
}

// NewRecover never treats a nonempty journal as free capacity. HTTP admission
// remains fenced until the caller reconciles against durable tasks and dead Jobs.
func NewRecover(path string, cap Resources, limits map[string]Limit) (*Controller, error) {
	c := &Controller{Capacity: cap, Active: map[string]Request{}, StartInterval: 750 * time.Millisecond, SourceInterval: 250 * time.Millisecond, Reconciling: true, Gov: Governor{Limits: limits, HealthySince: time.Now()}}
	input, e := os.Open(path)
	var valid int64
	var tail []byte
	if e == nil {
		reader := bufio.NewReader(input)
		for {
			line, err := reader.ReadBytes('\n')
			if err == io.EOF {
				tail = line
				break
			}
			if err != nil {
				input.Close()
				return nil, err
			}
			var row recoveredAudit
			if json.Unmarshal(line, &row) != nil || row.Sequence != c.seq+1 {
				input.Close()
				return nil, fmt.Errorf("invalid journal record at byte %d", valid)
			}
			c.seq = row.Sequence
			switch row.Type {
			case "ADMISSION_ADMITTED", "ADMISSION_REJECTED":
				var d Decision
				if json.Unmarshal(row.Data, &d) != nil {
					input.Close()
					return nil, fmt.Errorf("invalid admission journal")
				}
				if row.Type == "ADMISSION_ADMITTED" {
					if d.ID == "" || !d.Requested.Valid() {
						input.Close()
						return nil, fmt.Errorf("invalid restored reservation")
					}
					if _, ok := c.Active[d.ID]; ok {
						input.Close()
						return nil, fmt.Errorf("duplicate live reservation")
					}
					role := d.Role
					if role == "" {
						role = "compute"
					}
					c.Active[d.ID] = Request{ID: d.ID, Role: role, Resources: d.Requested}
					c.Admitted++
				} else {
					c.Rejected++
					c.LastReject = &d
				}
				c.LastDecision = &d
			case "RESERVATION_RELEASED":
				var data struct {
					ID string `json:"id"`
				}
				if json.Unmarshal(row.Data, &data) != nil {
					input.Close()
					return nil, fmt.Errorf("invalid release journal")
				}
				delete(c.Active, data.ID)
			case "SOURCE_PERMIT_GRANTED", "SOURCE_PERMIT_QUARANTINE":
				// The last lease TTL in use (source_permit.go, Restart). A format 1 grant states none: that
				// format's TTL was the fixed default.
				var data struct {
					LeaseMS int64 `json:"lease_ms"`
				}
				c.previousLeaseTTL = defaultSourceLeaseTTL
				if json.Unmarshal(row.Data, &data) == nil && data.LeaseMS > 0 {
					c.previousLeaseTTL = time.Duration(data.LeaseMS) * time.Millisecond
				}
			case "CONTROLLER_RECONCILED":
				var data struct {
					Active []Request `json:"active"`
				}
				if json.Unmarshal(row.Data, &data) != nil {
					input.Close()
					return nil, fmt.Errorf("invalid reconciliation journal")
				}
				c.Active = map[string]Request{}
				for _, r := range data.Active {
					if r.ID == "" || !r.Resources.Valid() {
						input.Close()
						return nil, fmt.Errorf("invalid reconciled request")
					}
					if _, ok := c.Active[r.ID]; ok {
						input.Close()
						return nil, fmt.Errorf("duplicate reconciled request")
					}
					c.Active[r.ID] = r
				}
			}
			valid += int64(len(line))
		}
		input.Close()
	} else if !os.IsNotExist(e) {
		return nil, e
	}
	for _, r := range c.Active {
		c.Used = c.Used.Add(r.Resources)
	}
	if len(tail) > 0 {
		// Preserve the interrupted final write, but never repair malformed interior records.
		if e = os.WriteFile(fmt.Sprintf("%s.torn-%d", path, time.Now().UnixNano()), tail, 0600); e != nil {
			return nil, e
		}
	}
	c.Log, e = os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0600)
	if e != nil {
		return nil, e
	}
	if len(tail) > 0 {
		if e = c.Log.Truncate(valid); e == nil {
			e = c.Log.Sync()
		}
		if e != nil {
			c.Log.Close()
			return nil, e
		}
	}
	if _, e = c.Log.Seek(0, io.SeekEnd); e != nil {
		c.Log.Close()
		return nil, e
	}
	if !c.audit("CONTROLLER_RECOVERY_STARTED", map[string]any{"tail_bytes": len(tail), "previous_reserved": c.Used}) {
		c.Log.Close()
		return nil, fmt.Errorf("recovery audit unavailable")
	}
	return c, nil
}

func (c *Controller) Reconcile(active []Request) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if !c.Reconciling {
		return fmt.Errorf("controller already reconciled")
	}
	desired := map[string]Request{}
	used := Resources{}
	for _, r := range active {
		if r.ID == "" || !r.Resources.Valid() || !r.Resources.Fits(c.Capacity) {
			return fmt.Errorf("invalid recovered task reservation")
		}
		if _, ok := desired[r.ID]; ok {
			return fmt.Errorf("duplicate recovered task reservation")
		}
		desired[r.ID] = r
		used = used.Add(r.Resources)
	}
	if !used.Fits(c.Capacity) {
		return fmt.Errorf("recovered tasks exceed current capacity")
	}
	var dropped []string
	for id := range c.Active {
		if _, ok := desired[id]; !ok {
			dropped = append(dropped, id)
		}
	}
	if !c.audit("CONTROLLER_RECONCILED", map[string]any{"active": active, "reserved": used, "dropped_stale_reservations": dropped, "previous_tree_fenced": true}) {
		return fmt.Errorf("reconciliation audit unavailable")
	}
	c.Active = desired
	c.Used = used
	c.Reconciling = false
	c.lastStart = time.Now()
	c.Gov = Governor{Limits: c.Gov.Limits, HealthySince: time.Now()}
	// Old operational samples/permits are not replayed. Fresh metrics and warmup are mandatory.
	return nil
}
