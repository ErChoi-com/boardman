/* element {"kind":"note","title":"Note","group":"Tools","about":"Your own words on the page: what to try, what to look for.",
 "size":[5,2],"least":[2,1],"bind":{},
 "props":{"text":{"type":"text","default":"Write this under Arrange","label":"Text"},"size":{"type":"number","default":14,"label":"Letter size"}}} */
Bench.element("note", {
  bare: true,
  draw(body, me) { body.append(Bench.h("div", { text: me.props.text, style: `font-size:${Math.min(Math.max(me.props.size, 11), 48)}px;white-space:pre-wrap;overflow:hidden;padding:4px 2px` })); return {}; },
});
