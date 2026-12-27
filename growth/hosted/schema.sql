-- Apply only to a dedicated Campaign Ledger database. No destructive migration.
CREATE SCHEMA IF NOT EXISTS cl;
CREATE TABLE cl.workspaces(id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL CHECK(length(name) BETWEEN 1 AND 80), owner_id text NOT NULL UNIQUE, current_rev integer NOT NULL DEFAULT 0, created_at timestamptz DEFAULT now());
CREATE TABLE cl.members(workspace uuid REFERENCES cl.workspaces(id), actor text NOT NULL, role text NOT NULL CHECK(role IN ('owner','reviewer')), PRIMARY KEY(workspace,actor));
CREATE TABLE cl.catalog(report_id text PRIMARY KEY CHECK(report_id ~ '^[0-9a-f]{64}$'), scenario text UNIQUE NOT NULL, decision text NOT NULL, provenance text NOT NULL);
CREATE TABLE cl.revisions(workspace uuid REFERENCES cl.workspaces(id), revision integer CHECK(revision>0), report_id text REFERENCES cl.catalog(report_id), created_by text NOT NULL, created_at timestamptz DEFAULT now(), status text NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','submitted','approved','changes_requested')), submitted_by text, reviewed_by text, PRIMARY KEY(workspace,revision));
CREATE TABLE cl.audit(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, workspace uuid REFERENCES cl.workspaces(id), actor text NOT NULL, action text NOT NULL, revision integer, happened_at timestamptz DEFAULT now());
CREATE TABLE cl.invites(hash text PRIMARY KEY CHECK(hash ~ '^[0-9a-f]{64}$'), workspace uuid REFERENCES cl.workspaces(id), created_by text NOT NULL, expires_at timestamptz NOT NULL DEFAULT now()+interval '24 hours', used_by text);
CREATE TABLE cl.keys(hash text PRIMARY KEY CHECK(hash ~ '^[0-9a-f]{64}$'), workspace uuid UNIQUE REFERENCES cl.workspaces(id), created_at timestamptz DEFAULT now());
CREATE TABLE cl.events(workspace uuid REFERENCES cl.workspaces(id), event_id text CHECK(octet_length(event_id) BETWEEN 1 AND 256), campaign_id text NOT NULL CHECK(octet_length(campaign_id) BETWEEN 1 AND 256), event_type text NOT NULL CHECK(event_type IN ('impression','click','conversion')), event_time_ms bigint NOT NULL, received_at timestamptz DEFAULT now(), PRIMARY KEY(workspace,event_id));
CREATE TABLE cl.ingestion(workspace uuid REFERENCES cl.workspaces(id) PRIMARY KEY, batches bigint NOT NULL DEFAULT 0, accepted bigint NOT NULL DEFAULT 0, duplicates bigint NOT NULL DEFAULT 0, conflicts bigint NOT NULL DEFAULT 0, last_at timestamptz);
CREATE INDEX ON cl.audit(workspace,id DESC);
CREATE OR REPLACE FUNCTION cl.command(p_actor text,p_op text,p jsonb DEFAULT '{}'::jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,cl AS $$
DECLARE w cl.workspaces%ROWTYPE; member_role text; rv cl.revisions%ROWTYPE; v_inv cl.invites%ROWTYPE; n integer; res jsonb; rid text;
BEGIN
 IF p_actor IS NULL OR length(p_actor) NOT BETWEEN 1 AND 200 THEN RAISE EXCEPTION 'unauthorized'; END IF;
 IF p_op='list' THEN
  RETURN COALESCE((SELECT jsonb_agg(jsonb_build_object('id',x.id,'name',x.name,'role',m.role,'current_revision',x.current_rev) ORDER BY x.created_at) FROM cl.workspaces x JOIN cl.members m ON x.id=m.workspace WHERE m.actor=p_actor),'[]'::jsonb);
 ELSIF p_op='create' THEN
  IF length(trim(p->>'name')) NOT BETWEEN 1 AND 80 THEN RAISE EXCEPTION 'invalid name'; END IF;
  INSERT INTO cl.workspaces(name,owner_id) VALUES(trim(p->>'name'),p_actor) RETURNING * INTO w;
  INSERT INTO cl.members VALUES(w.id,p_actor,'owner');
  INSERT INTO cl.ingestion(workspace) VALUES(w.id);
  INSERT INTO cl.audit(workspace,actor,action) VALUES(w.id,p_actor,'workspace_created');
  RETURN jsonb_build_object('id',w.id);
 ELSIF p_op='accept_invite' THEN
  SELECT * INTO v_inv FROM cl.invites WHERE hash=p->>'hash' FOR UPDATE;
  IF NOT FOUND OR v_inv.used_by IS NOT NULL OR v_inv.expires_at<=now() OR v_inv.created_by=p_actor THEN RAISE EXCEPTION 'invalid invitation'; END IF;
  IF EXISTS(SELECT 1 FROM cl.members WHERE workspace=v_inv.workspace AND actor=p_actor) THEN RAISE EXCEPTION 'already member'; END IF;
  INSERT INTO cl.members VALUES(v_inv.workspace,p_actor,'reviewer');
  UPDATE cl.invites SET used_by=p_actor WHERE hash=v_inv.hash;
  INSERT INTO cl.audit(workspace,actor,action) VALUES(v_inv.workspace,p_actor,'reviewer_joined');
  RETURN jsonb_build_object('id',v_inv.workspace);
 END IF;
 -- Serialize all workspace operations; membership always checked before returning data.
 SELECT * INTO w FROM cl.workspaces WHERE id=(p->>'workspace')::uuid FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'workspace unavailable'; END IF;
 SELECT role INTO member_role FROM cl.members WHERE workspace=w.id AND actor=p_actor;
 IF member_role IS NULL THEN RAISE EXCEPTION 'workspace unavailable'; END IF;
 IF p_op='state' THEN
   RETURN jsonb_build_object('id',w.id,'name',w.name,'role',member_role,'current_revision',w.current_rev,
   'revisions',COALESCE((SELECT jsonb_agg(to_jsonb(r)||jsonb_build_object('scenario',c.scenario,'decision',c.decision,'provenance',c.provenance) ORDER BY r.revision DESC) FROM cl.revisions r JOIN cl.catalog c USING(report_id) WHERE r.workspace=w.id),'[]'::jsonb),
   'audit',COALESCE((SELECT jsonb_agg(to_jsonb(a) ORDER BY a.id DESC) FROM (SELECT id,action,revision,happened_at FROM cl.audit WHERE workspace=w.id ORDER BY id DESC LIMIT 50) a),'[]'::jsonb),
   'ingestion',(SELECT to_jsonb(i)-'workspace' FROM cl.ingestion i WHERE i.workspace=w.id),
   'counts',COALESCE((SELECT jsonb_object_agg(q.event_type,q.n) FROM (SELECT event_type,count(*) AS n FROM cl.events WHERE workspace=w.id GROUP BY event_type) q),'{}'::jsonb));
 ELSIF p_op='publish' THEN
   IF member_role<>'owner' THEN RAISE EXCEPTION 'owner required'; END IF;
   SELECT report_id INTO rid FROM cl.catalog WHERE scenario=p->>'scenario';
   IF NOT FOUND THEN RAISE EXCEPTION 'unknown report'; END IF;
   IF w.current_rev>=100 THEN RAISE EXCEPTION 'revision limit'; END IF;
   n:=w.current_rev+1;
   INSERT INTO cl.revisions(workspace,revision,report_id,created_by) VALUES(w.id,n,rid,p_actor);
   UPDATE cl.workspaces SET current_rev=n WHERE id=w.id;
   INSERT INTO cl.audit(workspace,actor,action,revision) VALUES(w.id,p_actor,'published',n);
   RETURN jsonb_build_object('revision',n,'report_id',rid);
 ELSIF p_op='invite' THEN
   IF member_role<>'owner' THEN RAISE EXCEPTION 'owner required'; END IF;
   IF (SELECT count(*) FROM cl.invites WHERE workspace=w.id AND expires_at>now())>=20 THEN RAISE EXCEPTION 'invitation limit'; END IF;
   INSERT INTO cl.invites(hash,workspace,created_by) VALUES(p->>'hash',w.id,p_actor);
   INSERT INTO cl.audit(workspace,actor,action) VALUES(w.id,p_actor,'reviewer_invited');
   RETURN jsonb_build_object('ok',true);
 ELSIF p_op='key' THEN
   IF member_role<>'owner' THEN RAISE EXCEPTION 'owner required'; END IF;
   INSERT INTO cl.keys(hash,workspace) VALUES(p->>'hash',w.id) ON CONFLICT(workspace) DO UPDATE SET hash=excluded.hash,created_at=now();
   INSERT INTO cl.audit(workspace,actor,action) VALUES(w.id,p_actor,'ingestion_key_rotated');
   RETURN jsonb_build_object('ok',true);
 ELSIF p_op='export' THEN
   RETURN COALESCE((SELECT jsonb_agg(to_jsonb(e) ORDER BY e.event_id) FROM (SELECT event_id,campaign_id,event_type,event_time_ms FROM cl.events WHERE workspace=w.id AND event_id>COALESCE(p->>'after','') ORDER BY event_id LIMIT 1000) e),'[]'::jsonb);
 ELSIF p_op IN ('submit','approve','changes_requested') THEN
   IF (p->>'revision')::integer IS DISTINCT FROM w.current_rev OR w.current_rev=0 THEN RAISE EXCEPTION 'stale revision'; END IF;
   SELECT * INTO rv FROM cl.revisions WHERE workspace=w.id AND revision=w.current_rev FOR UPDATE;
   IF rv.report_id IS DISTINCT FROM p->>'report_id' THEN RAISE EXCEPTION 'stale revision'; END IF;
   IF p_op='submit' THEN
      IF member_role<>'owner' OR rv.status<>'draft' THEN RAISE EXCEPTION 'invalid submission'; END IF;
      UPDATE cl.revisions SET status='submitted',submitted_by=p_actor WHERE workspace=w.id AND revision=rv.revision;
   ELSE
      IF member_role<>'reviewer' OR rv.status<>'submitted' OR rv.submitted_by=p_actor THEN RAISE EXCEPTION 'independent reviewer required'; END IF;
      UPDATE cl.revisions SET status=CASE WHEN p_op='approve' THEN 'approved' ELSE 'changes_requested' END,reviewed_by=p_actor WHERE workspace=w.id AND revision=rv.revision;
   END IF;
   INSERT INTO cl.audit(workspace,actor,action,revision) VALUES(w.id,p_actor,p_op,rv.revision);
   RETURN jsonb_build_object('ok',true);
 END IF;
 RAISE EXCEPTION 'invalid operation';
END $$;
CREATE OR REPLACE FUNCTION cl.ingest(p_hash text,p_events jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,cl AS $$
DECLARE w uuid; event jsonb; old cl.events%ROWTYPE; n integer:=0; d integer:=0; c integer:=0; total integer; i cl.ingestion%ROWTYPE;
BEGIN
 SELECT workspace INTO w FROM cl.keys WHERE hash=p_hash;
 IF NOT FOUND THEN RAISE EXCEPTION 'invalid ingestion key'; END IF;
 PERFORM 1 FROM cl.workspaces WHERE id=w FOR UPDATE;
 -- Recheck the key after lock so a rotated token cannot write after rotation.
 IF NOT EXISTS(SELECT 1 FROM cl.keys WHERE workspace=w AND hash=p_hash) THEN RAISE EXCEPTION 'invalid ingestion key'; END IF;
 IF jsonb_typeof(p_events)<>'array' OR jsonb_array_length(p_events) NOT BETWEEN 1 AND 500 THEN RAISE EXCEPTION 'invalid batch'; END IF;
 SELECT * INTO i FROM cl.ingestion WHERE workspace=w;
 IF i.batches>=100000 THEN RAISE EXCEPTION 'batch quota'; END IF;
 total:=i.accepted;
 FOR event IN SELECT value FROM jsonb_array_elements(p_events) LOOP
   -- DB constraints protect shape; API validates length/types, and null is rejected here.
   IF event->>'event_id' IS NULL OR event->>'campaign_id' IS NULL OR event->>'event_type' IS NULL OR event->>'event_time_ms' IS NULL THEN RAISE EXCEPTION 'invalid batch'; END IF;
   SELECT * INTO old FROM cl.events WHERE workspace=w AND event_id=event->>'event_id';
   IF FOUND THEN
     IF old.campaign_id=event->>'campaign_id' AND old.event_type=event->>'event_type' AND old.event_time_ms=(event->>'event_time_ms')::bigint THEN d:=d+1; ELSE c:=c+1; END IF;
   ELSE
     IF total+n>=100000 THEN RAISE EXCEPTION 'event quota'; END IF;
     INSERT INTO cl.events(workspace,event_id,campaign_id,event_type,event_time_ms) VALUES(w,event->>'event_id',event->>'campaign_id',event->>'event_type',(event->>'event_time_ms')::bigint);
     n:=n+1;
   END IF;
 END LOOP;
 UPDATE cl.ingestion SET batches=batches+1,accepted=accepted+n,duplicates=duplicates+d,conflicts=conflicts+c,last_at=now() WHERE workspace=w;
 RETURN jsonb_build_object('accepted',n,'duplicate',d,'conflicting',c,'outcome','committed');
END $$;
REVOKE ALL ON ALL TABLES IN SCHEMA cl FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA cl FROM PUBLIC;
