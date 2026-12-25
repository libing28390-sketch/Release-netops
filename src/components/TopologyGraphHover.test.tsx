import { act, cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import Graph from './TopologyGraph';
const { iconUrl } = vi.hoisted(() => ({ iconUrl: () => undefined }));
vi.mock('../hooks/useTopologyIcons', () => ({ useTopologyIcons: () => ({ catalog: null, reload: vi.fn(), iconUrl, customIconUrl: iconUrl }) }));
const ds = Array.from({ length: 10 }, (_, i) => ({
  id: 'd'+i, ip_address: '192.0.2.'+(i+1), hostname: 'device-'+i, status: 'online',
  role: i < 2 ? 'core' : 'access', site: 'lab', site_id: 'lab',
}));
const ls = ds.slice(1).map((_, j) => ({
  id:'l'+j, link_key:'l'+j, source_device_id:'d'+(j%2), target_device_id:'d'+(j+1), source_port:'GE0/1', target_port:'GE0/2', relation_type:'PHYSICAL', bandwidth_mbps:1000,
})).filter(item => item.source_device_id!==item.target_device_id);
const saved: [object,string,PropertyDescriptor | undefined][]=[];
const insert=(obj:object,k:string,value:unknown)=>{ saved.push([obj,k,Object.getOwnPropertyDescriptor(obj,k)]); Object.defineProperty(obj,k,{configurable:true,value}); };
beforeEach(()=>{
  localStorage.clear();
  vi.stubGlobal('ResizeObserver',class { observe(){} disconnect(){} });
  vi.stubGlobal('fetch',vi.fn().mockRejectedValue(new Error('Offline topology fixture')));
  insert(HTMLElement.prototype,'clientWidth',1200); insert(HTMLElement.prototype,'clientHeight',800);
  insert(SVGElement.prototype,'getBBox',function(this:SVGElement) { if(this.closest('[style*="display: none"]')) return {x:0,y:0,width:0,height:0}; const t=this.textContent?.length || 1; return {x:-t*3,y:-6,width:t*6,height:12}; });
  insert(SVGSVGElement.prototype,'viewBox',{baseVal:{x:0,y:0,width:1200,height:800}});
  insert(SVGSVGElement.prototype,'createSVGPoint',()=>({x:0,y:0,matrixTransform(){return this;}}));
});
afterEach(()=>{
  cleanup();
  for(const [o,k,d] of saved.splice(0).reverse()) if(d) Object.defineProperty(o,k,d); else Reflect.deleteProperty(o,k);
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
const probe=(Component: typeof Graph)=>{
  const props={devices:ds,links:ls,language:'en',layoutScope:'wired' as const};
  const {container,unmount}=render(<Component {...props}/>);
  const svg=container.querySelector<SVGSVGElement>('svg.topology-graph-svg')!;
  const theDefs=svg.querySelector('defs');
  const getPaths=()=>Array.from(svg.querySelectorAll<SVGPathElement>('path.link-hit'));
  const visible=()=>Array.from(svg.querySelectorAll<SVGGElement>('.topology-port-label-group')).map(x=>[x.style.display, ...Array.from(x.children).map(y=>[y.getAttribute('transform'),y.getAttribute('style')])]);
  const initialPaths=getPaths().map(x=>x.getAttribute('d'));
  const initialLabels=visible();
  expect(initialPaths.length).toBeGreaterThan(0); expect(theDefs).not.toBeNull();
  const hit1=getPaths()[0], hit2=()=>getPaths().at(-1)!;
  fireEvent.pointerEnter(hit1);
  const first=visible(), firstSame=theDefs===svg.querySelector('defs'), firstPath=hit1===getPaths()[0];
  fireEvent.pointerEnter(hit2());
  const second=visible();
  vi.useFakeTimers();
  fireEvent.pointerLeave(hit2());
  act(()=>vi.advanceTimersByTime(200));
  const cleared=visible();
  const result={first,second,cleared,initialLabels,firstSame,firstPath,paths:getPaths().map(x=>x.getAttribute('d')),initialPaths};
  unmount();
  vi.useRealTimers();
  return result;
};
describe('incremental topology hover',()=>{
  it('keeps the graph DOM and path layout while preserving label placement for two edges',()=>{
    const candidate=probe(Graph);
    expect(candidate.firstSame).toBe(true);
    expect(candidate.firstPath).toBe(true);
    expect(candidate.cleared).toEqual(candidate.initialLabels);
    expect(candidate.second).not.toEqual(candidate.first);
    expect(candidate.paths).toEqual(candidate.initialPaths);
    expect(candidate.first).not.toEqual(candidate.initialLabels);
  });
});

