// Exercise the actual embedded page without contacting a physical board.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
const page=readFileSync(new URL('../firmware/src/index.html',import.meta.url),'utf8')
const elements=Object.fromEntries([...page.matchAll(/ id="(\w+)"/g)].map(m=>[m[1],{}]))
let draws=0
elements.trace={
  clientWidth:320,clientHeight:200,
  getContext(){return new Proxy({}, {get:()=>()=>draws++})}
}
let value={seq:65535,raw:0,mv:0},now=250,next,requests=0
const scope={
  AbortController,window:{addEventListener(){}},
  document:{getElementById:id=>elements[id]},performance:{now:()=>now},
  async fetch(url){assert.equal(url,'/api/sample');requests++;return {ok:true,json:async()=>({std_uv:123,pp:9,gap_us:1010,rev_id:0x2003,...value})}},
  setTimeout(fn,ms){if(ms===250)next=fn},clearTimeout(){}
}
runInNewContext(page.split('<script>')[1].split('</script>')[0],scope)
await new Promise(resolve=>setImmediate(resolve))
assert.equal(elements.voltage.textContent,'0.000')
assert.equal(elements.std.textContent,'123 µV')
assert.equal(elements.revision.textContent,'Rev V')
value={seq:0,raw:65535,mv:3300,rev_id:0x1003}
now+=250
await next()
assert.equal(elements.voltage.textContent,'3.300')
assert.equal(elements.low.textContent,'0.000 V')
assert.equal(elements.high.textContent,'3.300 V')
assert.ok(draws>0)
assert.equal(elements.revision.textContent,'复核 0x1003')
elements.toggle.onclick()
await next()
assert.equal(requests,2)
elements.toggle.onclick()
now+=1600
await next()
assert.equal(elements.voltage.textContent,'—')
assert.equal(elements.std.textContent,'—')
value={seq:3,raw:32768,mv:3300}
await next()
assert.equal(elements.link.className,'')
now+=31000
value={seq:4,raw:32768,mv:1650}
await next()
assert.equal(elements.low.textContent,'1.650 V')
assert.equal(elements.high.textContent,'1.650 V')
assert.equal(elements.link.className,'ok')
console.log('PASS scale, wraparound, pause, stale, invalid sample, reconnect and history expiry')
