// 用 SkyHelper 自带的真实玩家物品，重新编码成 Hypixel API 的格式，并算出 SkyHelper 的答案。
// 用法见 README.md：node build.js <SkyHelper-Networth> <pricesV2.json> <NEU-REPO> <输出.json.gz>
const [SHN,PRICES,NEU,OUT]=process.argv.slice(2);
const fs=require('fs'),zlib=require('zlib'),nbt=require(SHN+'/node_modules/prismarine-nbt');
const {setItems}=require(SHN+'/constants/itemsMap');
const items=JSON.parse(fs.readFileSync(SHN+'/examples/items.json'));
const prices=JSON.parse(fs.readFileSync(PRICES));
const ess=JSON.parse(fs.readFileSync(NEU+'/constants/essencecosts.json'));
const gem=JSON.parse(fs.readFileSync(NEU+'/constants/gemstonecosts.json'));
// ---- 物品库
const cats=['ACCESSORY','NECKLACE','GLOVES','BRACELET','BELT','CLOAK','VACUUM'];
const meta={};
function costs(id){const e=ess[id.replace(/^STARRED_/,'')]||ess[id];if(!e)return;const out=[];for(let i=1;e[i]!==undefined;i++){const l=[{type:'ESSENCE',essence_type:e.type.toUpperCase(),amount:e[i]}];for(const x of (e.items||{})[i]||[]){const[k,n]=x.split(':');if(k!=='SKYBLOCK_COIN')l.push({type:'ITEM',item_id:k,amount:+n})}out.push(l)}return out}
function add(it){const x=it.tag?.ExtraAttributes;if(!x?.id)return;const m=meta[x.id]??={id:x.id,name:x.id};const last=(it.tag.display?.Lore||[]).at(-1)||'';for(const c of cats)if(last.includes(c)&&!last.includes('HATC'))m.category=c;
 const u=costs(x.id);if(u?.length)m.upgrade_costs=u;
 const slots=[];const g=gem[x.id]||{};for(const k in g)slots.push({slot_type:k.replace(/_\d+$/,''),costs:g[k].map(c=>{const[a,n]=c.split(':');return a==='SKYBLOCK_COIN'?{type:'COINS',coins:+n}:{type:'ITEM',item_id:a,amount:+n}})});
 for(const k of Object.keys(x.gems||{}))if(/_\d+$/.test(k)&&!(k in g))slots.push({slot_type:k.replace(/_\d+$/,'')});
 if(slots.length>(m.gemstone_slots?.length||0))m.gemstone_slots=slots}
for(const c in items)if(!['sacks','essence','pets'].includes(c))items[c].forEach(add);
setItems(Object.values(meta));
// ---- 编码
function tag(v,k){if(typeof v==='string')return nbt.string(v);if(typeof v==='boolean')return nbt.byte(v?1:0);if(typeof v==='number')return Number.isInteger(v)?(Math.abs(v)<2**31?nbt.int(v):nbt.long([Math.floor(v/2**32),v|0])):nbt.double(v);
 if(Array.isArray(v)){if(!v.length)return nbt.list(nbt.string([]));if(typeof v[0]==='string')return nbt.list(nbt.string(v));if(typeof v[0]==='number')return {type:k&&k.endsWith('data')?'byteArray':'intArray',value:v};return nbt.list(nbt.comp(v.map(o=>comp(o))))}
 if(v===null||v===undefined)return nbt.string('');return nbt.comp(comp(v))}
function comp(o){const r={};for(const k in o){if(o[k]===null)continue;r[k]=k==='Count'?nbt.byte(o[k]):tag(o[k],k)}return r}
const enc=l=>({data:zlib.gzipSync(nbt.writeUncompressed({type:'compound',name:'',value:{i:nbt.list(nbt.comp(l.map(comp)))}})).toString('base64')});
const chunk=(a,n)=>a.length?[a.slice(0,n),...chunk(a.slice(n),n)]:[];
for(const c in items)for(const it of items[c]){const b=it?.tag?.ExtraAttributes?.new_year_cake_bag_data;if(b&&!Array.isArray(b)&&typeof b!=='string')it.tag.ExtraAttributes.new_year_cake_bag_data=Object.values(b.data||b);delete it?.tag?.ExtraAttributes?.new_year_cake_bag_years}
const I=items;const mk=l=>enc(l);
const storage=Object.fromEntries(chunk(I.storage,45).map((x,i)=>[i,mk(x)]));
const armor={};const S=['HELMET','CHESTPLATE','LEGGINGS','BOOTS'];chunk(I.wardrobe,4).forEach((x,i)=>{armor[i]={};x.forEach((y,j)=>armor[i][S[j]]=mk([y]))});
const member={profile:{bank_account:0},leveling:{},currencies:{coin_purse:1e6,essence:Object.fromEntries(I.essence.map(e=>[e.id.replace('ESSENCE_',''),{current:e.amount}]))},
 inventory:{inv_armor:mk(I.armor),equipment_contents:mk(I.equipment),inv_contents:mk(I.inventory),ender_chest_contents:mk(I.enderchest),personal_vault_contents:mk(I.personal_vault),
  bag_contents:{talisman_bag:mk(I.accessories),fishing_bag:mk(I.fishing_bag),potion_bag:mk(I.potion_bag),sacks_bag:mk(I.sacks_bag),quiver:mk(I.quiver)},backpack_contents:storage,sacks_counts:Object.fromEntries(I.sacks.map(s=>[s.id,s.amount]))},
 loadout:{armor},shared_inventory:{carnival_mask_inventory_contents:mk(I.carnival_mask_inventory)},pets_data:{pets:I.pets}};
const museum={items:Object.fromEntries(I.museum.map((x,i)=>['m'+i,{items:mk([x])}])),special:[]};
(async()=>{const C=require(SHN+'/calculators/ProfileNetworthCalculator');
 const used={};const watch=new Proxy(prices,{get:(t,k)=>{if(t[k])used[k]=t[k];return t[k]}}); // 只保存用到的价格，文件才不会太大
 const o={prices:watch,stackItems:false,sortItems:false};
 const a=await new C(member,museum,0).getNetworth(o),b=await new C(member,museum,0).getNonCosmeticNetworth(o);
 const pick=t=>Object.fromEntries(Object.entries(t).map(([k,v])=>[k,v.total]));
 fs.writeFileSync(OUT,zlib.gzipSync(JSON.stringify({member,museum,meta,prices:used,expected:{networth:a.networth,unsoulbound:a.unsoulboundNetworth,noncosmetic:b.networth,categories:pick(a.types)}}),{level:9}));
 console.log(a.networth,Object.keys(used).length,fs.statSync(OUT).size);process.exit()})();
