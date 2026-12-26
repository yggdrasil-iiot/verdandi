-- DISPOSABLE DATABASE eidosbench only, run once per source.
-- Set source offset 0 for A, 1 for B before executing INSERT source/history.
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
CREATE TABLE source_records(id bigint PRIMARY KEY,station_id integer NOT NULL,raw_value integer NOT NULL);
CREATE TABLE historical_records(LIKE source_records INCLUDING ALL);
CREATE TABLE operational(id bigint PRIMARY KEY,balance bigint NOT NULL);
INSERT INTO source_records SELECT i,i%97,(i+0)%10000 FROM generate_series(1,4000000) i;
INSERT INTO historical_records SELECT i,i%97,(i+0)%10000 FROM generate_series(1,2000000) i;
INSERT INTO operational SELECT i,0 FROM generate_series(1,100000) i;
ANALYZE;
-- Enable track_io_timing/track_wal_io_timing and shared_preload_libraries=pg_stat_statements at startup.

