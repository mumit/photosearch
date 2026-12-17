-- Synthetic index created with photosearch v0.3.0 (e7c76ee).
-- Long zero runs in the fake float32 vectors are written as zeroblob expressions.
BEGIN TRANSACTION;
CREATE TABLE clips(uuid text, kind text, t real, vec blob, primary key(uuid, kind, t));
INSERT INTO "clips" VALUES('00000000-0000-0000-0000-000000000004','frame',6.0,CAST(zeroblob(26) || X'803f' || zeroblob(3044) AS BLOB));
CREATE TABLE meta(key text primary key, value text);
INSERT INTO "meta" VALUES('model','google/embeddinggemma-2');
INSERT INTO "meta" VALUES('vision_tokens','280');
INSERT INTO "meta" VALUES('library','/synthetic/Release Test.photoslibrary');
CREATE TABLE photos(
        uuid text primary key, date text, kind text, title text, place text,
        persons text, albums text, labels text, src text, vec blob, lat real, lon real, geo text, flags text, faces text, quick integer);
INSERT INTO "photos" VALUES('00000000-0000-0000-0000-000000000001','2004-06-15T12:00:00-08:00','photo','Scan 001','Seacliff','["Ada"]','["Ferry Prints"]','["Beach"]','/synthetic/Release Test.photoslibrary/Scan 001.jpg',CAST(X'0000000000000000000000000000803f' || zeroblob(3056) AS BLOB),NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "photos" VALUES('00000000-0000-0000-0000-000000000002','2004-06-16T12:00:00-07:00','photo','Tide pools','Seacliff','["Jun"]','["Ferry Prints"]','["Beach"]','/synthetic/Release Test.photoslibrary/Tide pools.jpg',CAST(X'000000000000000000000000cdcc4c3f0000000000000000000000009a99193f' || zeroblob(3040) AS BLOB),NULL,NULL,NULL,NULL,NULL,1);
INSERT INTO "photos" VALUES('00000000-0000-0000-0000-000000000003','2002-01-01T00:00:00-08:00','photo','Scan 002','','[]','["Ferry Prints"]','[]','/synthetic/Release Test.photoslibrary/Scan 002.jpg',CAST(zeroblob(22) || X'803f' || zeroblob(3048) AS BLOB),NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "photos" VALUES('00000000-0000-0000-0000-000000000004','2004-06-17T12:00:00-07:00','video','Ferry crossing','Seacliff','[]','[]','[]','/synthetic/Release Test.photoslibrary/Ferry crossing.mov',CAST(zeroblob(18) || X'803f' || zeroblob(3052) AS BLOB),NULL,NULL,NULL,NULL,NULL,NULL);
CREATE TABLE picks(uuid text, who text, at text, primary key(uuid, who));
INSERT INTO "picks" VALUES('00000000-0000-0000-0000-000000000001','Ada','2026-10-28T12:00:00');
INSERT INTO "picks" VALUES('00000000-0000-0000-0000-000000000001','Jun','2026-10-28T12:00:00');
CREATE TABLE portrait(name text primary key, uuid text, at text);
INSERT INTO "portrait" VALUES('Ada','00000000-0000-0000-0000-000000000001','2026-10-28T12:00:00');
CREATE TABLE recreate(uuid text primary key, person text, picked text, state text,
                   match text, no text);
CREATE TABLE redated(uuid text primary key, date text, photos_date text,
                   precision text, how text, at text);
INSERT INTO "redated" VALUES('00000000-0000-0000-0000-000000000001','2004-06-15T12:00:00-08:00','2002-01-01T00:00:00-08:00','month','from the album','2026-10-28T12:00:00');
CREATE TABLE skipped(uuid text primary key, reason text, at text);
CREATE TABLE texts(uuid text primary key, text text, at text);
INSERT INTO "texts" VALUES('00000000-0000-0000-0000-000000000001','Ferry Office','2026-10-28T12:00:00');
CREATE TABLE videos_done(uuid text primary key, frames int, sounds int, error text, at text);
INSERT INTO "videos_done" VALUES('00000000-0000-0000-0000-000000000004',1,0,NULL,'2026-10-28T12:00:00');
CREATE TABLE words(word text primary key, vec blob);
COMMIT;
