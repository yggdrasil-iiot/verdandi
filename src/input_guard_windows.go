package main

import (
	"fmt"
	"os"
	"syscall"
)

// Keep raw objects readable and prevent writes/deletes across all attempts and backoff.
// Windows sharing flags enforce the immutable-object lease, including for compaction.
func pinInputs(inputs []Obj) ([]*os.File, error) {
	var handles []*os.File
	for _, input := range inputs {
		name, e := syscall.UTF16PtrFromString(input.Path)
		if e != nil {
			closePins(handles)
			return nil, e
		}
		handle, e := syscall.CreateFile(name, syscall.GENERIC_READ, syscall.FILE_SHARE_READ, nil, syscall.OPEN_EXISTING, syscall.FILE_ATTRIBUTE_NORMAL, 0)
		if e != nil {
			closePins(handles)
			return nil, fmt.Errorf("immutable input unavailable: %s: %w", input.Path, e)
		}
		handles = append(handles, os.NewFile(uintptr(handle), input.Path))
	}
	return handles, nil
}
func closePins(handles []*os.File) {
	for _, file := range handles {
		file.Close()
	}
}
