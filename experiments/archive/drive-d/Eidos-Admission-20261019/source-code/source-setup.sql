-- Lab fixture only. Run separately on two empty eidosbench databases.
CREATE TABLE source_records(id bigint PRIMARY KEY, station_id integer NOT NULL, raw_value integer NOT NULL);
INSERT INTO source_records SELECT i,i%97,i%10000 FROM generate_series(1,4000000) AS i;
-- On DB b only: UPDATE source_records SET raw_value=raw_value+1;
CREATE TABLE operational(id integer PRIMARY KEY,balance bigint NOT NULL);
INSERT INTO operational SELECT i,0 FROM generate_series(1,100000) AS i;
ANALYZE source_records;
ANALYZE operational;
