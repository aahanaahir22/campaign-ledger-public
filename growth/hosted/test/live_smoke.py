import urllib.request, urllib.error, http.cookiejar, json, secrets, time, os
AUTH=os.environ.get('NEON_AUTH_BASE_URL','')
APP=os.environ.get('APP_ORIGIN','')
def call(opener,url,body=None,token=None,expect=200):
    headers={'Origin':APP,'Accept':'application/json'}
    if body is not None: headers['Content-Type']='application/json'
    if token: headers['Authorization']='Bearer '+token
    req=urllib.request.Request(url,data=json.dumps(body).encode() if body is not None else None,headers=headers,method='POST' if body is not None else 'GET')
    try:
        with opener.open(req,timeout=20) as resp: code=resp.status; result=json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        code=exc.code
        try: result=json.loads(exc.read())
        except: result={}
    if code!=expect:
        raise RuntimeError(f"{url.rsplit('/',1)[-1]}: got {code} expected {expect}, {result.get('message') or result.get('error') or result.get('code') or ''}")
    return result
def person(label):
    client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    email='campaign-ledger-qa-'+label+'-'+secrets.token_hex(5)+'@example.invalid'
    password=secrets.token_urlsafe(32)
    r=call(client,AUTH+'/sign-up/email',{'name':'Synthetic QA '+label,'email':email,'password':password})
    print('Created labelled test identity',label,flush=True)
    call(client,AUTH+'/sign-out',{})
    call(client,AUTH+'/sign-in/email',{'email':email,'password':password})
    session=call(client,AUTH+'/get-session')
    assert session.get('user')
    token=call(client,AUTH+'/token')['token']
    return client,token
def api(client,bearer,op,expect=200,**p):return call(client,APP+'/api/workspace',{'op':op,**p},bearer,expect)
def main():
    a,ta=person('owner');b,tb=person('reviewer');c,tc=person('outsider')
    w=api(a,ta,'create',name='Synthetic automated release verification')['id']
    assert len(api(c,tc,'list'))==0
    api(c,tc,'state',403,workspace=w)
    invitation=api(a,ta,'invite',workspace=w)['token']
    api(b,tb,'accept_invite',token=invitation)
    api(c,tc,'accept_invite',403,token=invitation)
    revision=api(a,ta,'publish',workspace=w,scenario='rollout')
    args={'workspace':w,**revision}
    api(a,ta,'submit',**args)
    api(a,ta,'approve',403,**args)
    api(b,tb,'approve',**args)
    assert api(b,tb,'state',workspace=w)['revisions'][0]['status']=='approved'
    corrected=api(a,ta,'publish',workspace=w,scenario='corrected')
    api(b,tb,'approve',409,**args)
    key=api(a,ta,'key',workspace=w)['token']
    event={'campaign_id':'synthetic-verification','event_id':'qa-'+secrets.token_hex(8),'event_type':'impression','event_time_ms':int(time.time()*1000)}
    r=api(a,key,'ingest',events=[event,event,{**event,'event_type':'click'}])
    assert [r[x] for x in ('accepted','duplicate','conflicting')]==[1,1,1],r
    assert api(a,key,'ingest',events=[event])['accepted']==0
    assert len(api(b,tb,'export',workspace=w))==1
    old=key;api(a,ta,'key',workspace=w)
    api(a,old,'ingest',401,events=[event])
    print('PASS: 3 labelled QA identities, signed sessions, isolation, one-time invitation, independent review, stale rejection, ingestion, duplicate/conflict, export and key rotation',flush=True)
    for client in (a,b,c):call(client,AUTH+'/sign-out',{})
if __name__=='__main__':
    if os.environ.get("ALLOW_SYNTHETIC_QA")!="yes" or not AUTH.startswith("https://") or not APP.startswith("https://"):
        raise SystemExit("Explicit ALLOW_SYNTHETIC_QA=yes, NEON_AUTH_BASE_URL and APP_ORIGIN required. Test creates synthetic accounts/workspace in the selected environment.")
    main()
