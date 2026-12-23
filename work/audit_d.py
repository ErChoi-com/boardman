import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad')
from audit_dump import load
def flat(d):
    o={}
    for k,v in d.items():
        if k.startswith('block/'):
            for i in v['items']: o[('R',k[6:],i['name'])]=i['byte_offset']
        if k.startswith('fieldset/'):
            for f in v.get('fields',[]): o[('F',k[9:],f['name'])]=(str(f['bit_offset']),f['bit_size'])
    return o
def diff(a,b):
    A,B=flat(load(a)),flat(load(b))
    s=lambda x:' '.join('.'.join(k[1:]) for k in sorted(x))
    print(f'#### {a} -> {b}: same {sum(A[k]==B.get(k) for k in A)} moved {sum(k in B and A[k]!=B[k] for k in A)}')
    print(' removed:',s(A.keys()-B.keys())[:900]); print(' added:',s(B.keys()-A.keys())[:900])
    print(' moved:',' '.join('.'.join(k[1:])+f':{A[k]}>{B[k]}' for k in A if k in B and A[k]!=B[k])[:900])
for p in ["usart_v1 usart_v2","usart_v2 usart_v3","usart_v3 usart_v4","i2c_v1 i2c_v2","i2c_v2 i2c_v3","spi_v1 spi_v2","spi_v2 spi_v3","spi_v3 spi_v4_i2s","spi_v4_i2s spi_v5_i2s","spi_v5_i2s spi_v6","timer_v1 timer_v2","timer_v2 timer_v3","timer_v1 timer_v3","dma_v1 dma_v2","bdma_v1 bdma_v2","gpdma_v1 lpdma_v1","adc_v2_f0 adc_v2_l0","adc_v2_l0 adc_v2_g0","adc_v3_l4 adc_v3_g4","adc_v3_f3 adc_v3_l4","adc_v2_g0 adc_v2_wba"]:
    diff(*p.split())
