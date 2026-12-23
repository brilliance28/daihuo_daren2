/* Local QR Model 2 byte-mode encoder, error correction L, versions 1–40. */
(function (root) {
  "use strict";
  const eccPerBlock = [0,7,10,15,20,26,18,20,24,30,18,20,24,26,30,22,24,28,30,28,28,28,28,30,30,26,28,30,30,30,30,30,30,30,30,30,30,30,30,30,30];
  const blockCounts = [0,1,1,1,1,1,2,2,2,2,4,4,4,4,4,6,6,6,6,7,8,8,9,9,10,12,12,12,13,14,15,16,17,18,19,19,20,21,22,24,25];
  const specs = eccPerBlock.map((degree, v) => {
    if (!v) return null;
    const count = blockCounts[v], n = 17 + 4 * v, k = Math.floor(v / 7) + 2;
    let modules = (16 * v + 128) * v + 64;
    if (v >= 2) modules -= (25 * k - 10) * k - 55;
    if (v >= 7) modules -= 36;
    const total = Math.floor(modules / 8), shortCount = count - total % count;
    const shortSize = Math.floor(total / count) - degree;
    const sizes = Array.from({length: count}, (_, i) => shortSize + Number(i >= shortCount));
    const step = v === 32 ? 26 : Math.floor((v * 4 + k * 2 + 1) / (k * 2 - 2)) * 2;
    const centers = v === 1 ? [] : [6, ...Array.from({length: k - 1}, (_, i) => n - 7 - (k - 2 - i) * step)];
    return [sizes, degree, centers];
  });
  function mul(a, b) {
    let result = 0;
    while (b) {
      if (b & 1) result ^= a;
      b >>>= 1;
      a = (a << 1) ^ ((a & 128) ? 0x11d : 0);
    }
    return result;
  }
  function parity(data, degree) {
    let gen = [1], power = 1;
    for (let i = 0; i < degree; i++, power = mul(power, 2)) {
      const next = Array(gen.length + 1).fill(0);
      gen.forEach((a, j) => { next[j] ^= a; next[j+1] ^= mul(a, power); });
      gen = next;
    }
    const work = [...data, ...Array(degree).fill(0)];
    for (let i = 0; i < data.length; i++) {
      const factor = work[i];
      gen.forEach((a, j) => { work[i+j] ^= mul(a, factor); });
    }
    return work.slice(data.length);
  }
  function matrix(text) {
    const bytes = new TextEncoder().encode(text);
    const version = specs.findIndex((s, i) => s && 4 + (i < 10 ? 8 : 16) + 8 * bytes.length <= 8*s[0].reduce((a,b)=>a+b));
    if (version < 1) throw new RangeError("商品链接过长，无法生成二维码");
    const [sizes, degree, centers] = specs[version], bits = [];
    const capacity = 8 * sizes.reduce((a,b)=>a+b);
    const push = (value, width) => { for (let i=width-1; i>=0; i--) bits.push((value >>> i)&1); };
    push(4,4); push(bytes.length,version < 10 ? 8 : 16); bytes.forEach(b=>push(b,8));
    push(0,Math.min(4,capacity-bits.length)); while (bits.length % 8) bits.push(0);
    for (let i=0; bits.length < capacity; i++) push(i%2 ? 0x11 : 0xec,8);
    const data = Array.from({length:capacity/8},(_,i)=>bits.slice(i*8,i*8+8).reduce((a,b)=>(a<<1)|b));
    let at=0;
    const blocks=sizes.map(n=>{const b=data.slice(at,at+n);at+=n;return b;});
    const ec=blocks.map(b=>parity(b,degree)), stream=[];
    for(let i=0;i<Math.max(...sizes);i++) for(const b of blocks) if(i<b.length) stream.push(b[i]);
    for(let i=0;i<degree;i++) for(const b of ec) stream.push(b[i]);
    const n=17+4*version, m=Array.from({length:n},()=>Array(n).fill(null));
    const set=(x,y,b)=>{if(x>=0&&y>=0&&x<n&&y<n)m[y][x]=Number(Boolean(b));};
    for(let i=0;i<n;i++){set(6,i,i%2===0);set(i,6,i%2===0);}
    for(const [x,y] of [[3,3],[n-4,3],[3,n-4]]) for(let dy=-4;dy<=4;dy++) for(let dx=-4;dx<=4;dx++){
      const d=Math.max(Math.abs(dx),Math.abs(dy));set(x+dx,y+dy,d!==2&&d!==4);
    }
    for(const y of centers) for(const x of centers){
      if((x===6&&(y===6||y===n-7))||(x===n-7&&y===6))continue;
      for(let dy=-2;dy<=2;dy++) for(let dx=-2;dx<=2;dx++) set(x+dx,y+dy,Math.max(Math.abs(dx),Math.abs(dy))!==1);
    }
    const f=i=>(0x77c4>>>i)&1; // Format BCH: L, mask 0.
    for(let i=0;i<6;i++)set(8,i,f(i));
    set(8,7,f(6));set(8,8,f(7));set(7,8,f(8));
    for(let i=9;i<15;i++)set(14-i,8,f(i));
    for(let i=0;i<8;i++)set(n-1-i,8,f(i));
    for(let i=8;i<15;i++)set(8,n-15+i,f(i));
    set(8,n-8,1);
    if(version>=7){
      let rem=version;
      for(let i=0;i<12;i++)rem=(rem<<1)^((rem>>>11)*0x1f25);
      const v=(version<<12)|rem;
      for(let i=0;i<18;i++){const x=n-11+i%3,y=Math.floor(i/3);set(x,y,(v>>>i)&1);set(y,x,(v>>>i)&1);}
    }
    let pos=0;
    for(let right=n-1;right>=1;right-=2){
      if(right===6)right=5;
      for(let i=0;i<n;i++){
        const y=((right+1)&2)===0?n-1-i:i;
        for(let x=right;x>=right-1;x--)if(m[y][x]===null){
          const bit=pos<stream.length*8?(stream[pos>>>3]>>>(7-(pos&7)))&1:0;
          set(x,y,bit^Number((x+y)%2===0));pos++;
        }
      }
    }
    return m;
  }
  function svg(text) {
    const m=matrix(text), n=m.length+8, path=[];
    m.forEach((row,y)=>row.forEach((p,x)=>{if(p)path.push(`M${x+4} ${y+4}h1v1h-1z`);}));
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${n} ${n}" role="img" aria-label="抖音商品直链二维码" shape-rendering="crispEdges"><path fill="white" d="M0 0h${n}v${n}H0z"/><path fill="black" d="${path.join("")}"/></svg>`;
  }
  const api={matrix,svg};
  if(typeof module==="object"&&module.exports)module.exports=api;
  else root.WorkbenchProductQR=api;
})(globalThis);
