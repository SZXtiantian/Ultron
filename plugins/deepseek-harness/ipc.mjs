import {openSync,readSync,writeSync,closeSync} from 'node:fs'
export function exchange(data) {
  const tx=openSync('../requests','w')
  const rx=openSync('../responses','r')
  try {
    const payload=Buffer.from(JSON.stringify(data)+'\n')
    for(let i=0;i<payload.length;) i+=writeSync(tx,payload,i,payload.length-i)
    const buf=Buffer.alloc(1024*1024)
    let n=0
    while(n<buf.length){
      const count=readSync(rx,buf,n,buf.length-n)
      if(!count) break
      n+=count
      if(buf[n-1]===10) return JSON.parse(buf.subarray(0,n))
    }
    throw Error('broken gateway')
  } finally {closeSync(tx);closeSync(rx)}
}
