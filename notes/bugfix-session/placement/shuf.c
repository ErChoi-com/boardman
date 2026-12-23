#define _GNU_SOURCE
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <errno.h>
#include <time.h>
#include <unistd.h>
#define N 64
#define SZ (1UL<<32)
static char*base[N];static size_t used[N];static int ready;static uint64_t st;static volatile int lk;
static void init(void){struct timespec t;clock_gettime(CLOCK_REALTIME,&t);st=(t.tv_nsec*2654435761u)^((uint64_t)getpid()<<32)^t.tv_sec|1;
 for(int i=0;i<N;i++)base[i]=mmap(0,SZ,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_NORESERVE,-1,0);ready=1;}
static void*al(size_t n,size_t a){while(__sync_lock_test_and_set(&lk,1));if(!ready)init();st^=st<<13;st^=st>>7;st^=st<<17;
 int i=(st>>20)%N;if(a<16)a=16;uintptr_t p=(uintptr_t)base[i]+used[i]+16;p=(p+a-1)&~(a-1);((size_t*)p)[-1]=n;used[i]=p+n-(uintptr_t)base[i];if(used[i]>SZ)*(volatile int*)0=0;__sync_lock_release(&lk);return(void*)p;}
void*malloc(size_t n){return al(n,16);}
void free(void*p){}
void*calloc(size_t a,size_t b){return al(a*b,16);}
void*realloc(void*p,size_t n){if(!p)return al(n,16);size_t o=((size_t*)p)[-1];if(n<=o)return p;void*q=al(n,16);memcpy(q,p,o);return q;}
void*memalign(size_t a,size_t n){return al(n,a);}
void*aligned_alloc(size_t a,size_t n){return al(n,a);}
int posix_memalign(void**r,size_t a,size_t n){*r=al(n,a);return 0;}
size_t malloc_usable_size(void*p){return p?((size_t*)p)[-1]:0;}
