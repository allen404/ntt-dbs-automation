# Mock Grafana for offline tests of helper/grafana_fetch.py. Dummy data only.
# Variants by dashboard uid: url, menu, slow, notable, anything else = 404.
import json, http.server, urllib.parse, sys
SIGNED = {"v": False}
CSV_OK = "Table,,,,,\\nMonth,Hostname,Interface,95 Percentile,Count\\nNov/2026,br-01,Gi0/1,410.0000 Mb/s,1\\nNov/2026,br-02,Gi0/2,12.5000 Mb/s,1\\n"
CSV_NOTABLE = '"Month","Hostname","Interface","95 Percentile"\\n"Nov/2026","br-01","Gi0/1","410.0000 Mb/s"\\n'
PICKER = """<div data-testid="data-testid template variable value selector hwtype" role="combobox"
 onclick="document.getElementById('opts').style.display='block'">hwtype</div>
<ul id="opts" style="display:none"><li role="option">Cisco Router</li><li role="option">Cisco Switch</li><li role="option">Juniper</li></ul>
<script>document.addEventListener('keydown',e=>{if(e.key==='Escape')document.getElementById('opts').style.display='none'});</script>"""
def page(body, csv, inspect_via_url, delay_ms=0):
    return f"""<html><head><title>Ops</title></head><body>{PICKER}
<div data-testid="data-testid Panel header Bandwidth In">Bandwidth In
 <button aria-label="Menu for panel with title Bandwidth In" onclick="document.getElementById('m').style.display='block'">⋮</button></div>
<div id="m" role="menu" style="display:none"><div role="menuitem" onclick="openInspect()">Inspect</div></div>
<div id="drawer"></div>
<script>
const q=new URLSearchParams(location.search);
function openInspect(){{const d=document.getElementById('drawer');
 d.innerHTML='<div role="tab">Data</div><div role="tab">JSON</div>';
 const b=document.createElement('button');b.textContent='Download CSV';
 b.onclick=()=>{{const hw=q.getAll('var-hwtype').join('|');
  const blob=new Blob([{json.dumps(csv.encode().decode('unicode_escape'))}+"#hwtype="+hw+"\\n"],{{type:'text/csv'}});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='Bandwidth In-data.csv';a.click();}};
 d.appendChild(b);}}
if({str(inspect_via_url).lower()} && q.get('inspect')) setTimeout(openInspect,{delay_ms});
</script></body></html>"""
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        self.send_response(code); self.send_header("Content-Type", ctype)
        for k,v in (extra or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(body.encode())
    def do_GET(self):
        u=urllib.parse.urlparse(self.path); uid=u.path.rsplit('/',1)[-1]
        if uid=="signin":  # simulates the user finishing SSO
            SIGNED["v"]=True; return self.send(302,"",extra={"Location":"/"})
        if u.path=="/status": return self.send(200 if SIGNED["v"] else 401,"")
        if not SIGNED["v"] and not u.path.startswith("/login"):
            return self.send(302,"",extra={"Location":"/login"})
        if u.path.startswith("/login"):
            return self.send(200,"<html><title>Grafana login</title><input type=password><script>setInterval(()=>fetch('/status').then(r=>{if(r.status==200)location='/'}),1000)</script></html>")
        if u.path=="/": return self.send(200,"<html><title>Home</title>home</html>")
        variants={"url":(CSV_OK,True,0),"menu":(CSV_OK,False,0),"slow":(CSV_OK,True,4000),"notable":(CSV_NOTABLE,True,0)}
        if uid in variants: return self.send(200,page("",*variants[uid]))
        if uid=="api_err": return self.send(500,"<html><title>500</title><div role=alert>Internal error</div></html>")
        self.send(404,"<html><title>Not found</title><div role=alert>Dashboard not found</div></html>")
http.server.ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),H).serve_forever()
