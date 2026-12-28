// Exercise the actual editor media script with a minimal DOM fixture (no network).
const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
const script=fs.readFileSync(0,'utf8');
const source='https://treasurecoast.today/images/source.webp';
const replacement='tct-media:sha256:'+'a'.repeat(64);
const second='tct-media:sha256:'+'b'.repeat(64);
class Element {
  constructor(){this.children=[];this.listeners={};this.dataset={};this.value='';this.disabled=false;}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
  addEventListener(name,fn){(this.listeners[name]??=[]).push(fn);}
  dispatchEvent(event){for(const fn of this.listeners[event.type]||[])fn(event);}
  setAttribute(name,value){this[name]=value;}
  focus(){}
  querySelector(selector){
    for(const child of this.children){
      if('#'+child.id===selector)return child;
      const nested=child.querySelector(selector);if(nested)return nested;
    }
    return null;
  }
}
function fixture(photos,cover=source,implicit=null){
  const ids=['carousel_json','image_url','carousel-list','add-slide','carousel-count','featured-preview','edit-status','article-form'];
  const elements=Object.fromEntries(ids.map(id=>[id,new Element()]));
  const draft=elements.carousel_json,list=elements['carousel-list'],featured=elements.image_url;
  draft.value=JSON.stringify(photos);Object.assign(draft.dataset,{editable:'true',sourceCover:source,implicitPhoto:JSON.stringify(implicit)});
  featured.value=cover;
  vm.runInNewContext(script,{document:{querySelector:sel=>elements[sel.slice(1)]||null,createElement:()=>new Element()},URL,Event});
  function set(sel,value,event){
    const element=elements[sel.slice(1)]||list.querySelector(sel);assert.ok(element,sel);
    element.value=value;element.dispatchEvent(new Event(event));
  }
  return {values:()=>JSON.parse(draft.value),set,list,featured,add:()=>elements['add-slide'].dispatchEvent(new Event('click'))};
}
const old={url:source,alt:'Original alt',caption:'Original caption',credit:'Original photographer',sha256:'c'.repeat(64)};
const f=fixture([],source,old);
assert.deepEqual(f.values(),[]); // a copy-only save cannot manufacture a gallery
assert.equal(f.list.querySelector('#slide-1-credit').value,old.credit);
f.set('#image_url',replacement,'change');
assert.deepEqual(f.values(),[{url:replacement,alt:'',caption:'',credit:''}]);
f.set('#slide-1-alt','Lead alt','input');
f.set('#slide-1-credit','Lead credit','input');
f.add();
f.set('#slide-2-url',second,'change');
f.set('#slide-2-alt','Second alt','input');
f.set('#slide-2-caption','Second caption','input');
assert.deepEqual(f.values(),[
  {url:replacement,alt:'Lead alt',caption:'',credit:'Lead credit'},
  {url:second,alt:'Second alt',caption:'Second caption',credit:''}
]);
f.set('#slide-2-url',source,'change');
assert.deepEqual(f.values()[1],{url:source,alt:'',caption:'',credit:''});
assert.equal(f.list.querySelector('#slide-2-alt').value,'');
assert.equal(f.values()[0].credit,'Lead credit');
const legacy=fixture([],replacement,old);
assert.deepEqual(legacy.values(),[{url:replacement,alt:'',caption:'',credit:''}]);
const multi=fixture([old,{url:second,alt:'Another',credit:'Another credit'}]);
multi.set('#slide-1-url',replacement,'change');
assert.equal(multi.values()[0].credit,'');
assert.equal(multi.values()[1].credit,'Another credit');
assert.equal(multi.featured.value,replacement);
