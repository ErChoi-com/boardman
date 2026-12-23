#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
__attribute__((section(".noinit"))) volatile uint32_t seen;
int main(void){
#ifdef RST
 if(seen!=0x1234){seen=0x1234; R(0xE000ED0C)=0x05FA0004; for(;;);}
 R(0x50070000)=1; R(0xE000ED08);
#endif
#ifdef BB
 R(BB)=1; (void)R(BB);
#endif
#ifdef AD
 (void)R(AD); R(AD)=1;
#endif
#ifdef SWEEP
 static const uint32_t a[]={0x40021018,0x40022000,0x40002C00,0x40003000,0x40007000,0x40006C04,0x40005C00,0x40006000,0xE0042004,0xE000E010,0xE0001000,0x1FFFF7E8,0x40013800,0x40010000,0x40010C00,0x40012400,0x40020000,0x40023000};
 for(unsigned i=0;i<sizeof a/4;i++){uint32_t v=R(a[i]); R(a[i])=v;}
#endif
 for(;;);}
__attribute__((section(".vectors"),used)) void*const v[16]={(void*)0x20001000,(void*)main};
