/* USB/IP client + what the kernel made of the device: evdev events, hidraw descriptor, ttyACM echo, a disk's files */
#include <errno.h>
#include <arpa/inet.h>
#include <dirent.h>
#include <fcntl.h>
#include <linux/hidraw.h>
#include <linux/input.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>
static double now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
static int rd(int s,void*b,int n){int k=0;while(k<n){int r=read(s,(char*)b+k,n-k);if(r<=0)return -1;k+=r;}return 0;}
static int attach(const char*ip,int port){
  struct sockaddr_in a={.sin_family=AF_INET,.sin_port=htons(port)};inet_pton(AF_INET,ip,&a.sin_addr);
  for(int i=0;i<60;i++){
    int s=socket(AF_INET,SOCK_STREAM,0);
    if(connect(s,(void*)&a,sizeof a)==0){
      uint8_t q[40]={1,0x11,0x80,3};strcpy((char*)q+8,"1-1");write(s,q,40);
      uint8_t r[320];
      if(rd(s,r,8)==0&&r[7]==0&&rd(s,r+8,312)==0){
        printf("G import vid %02x%02x pid %02x%02x\n",r[308-0-0],r[309],r[310],r[311]);
        char p[256]="/sys/devices/platform/vhci_hcd.0/attach",l[64];int f=open(p,O_WRONLY);
        int n=sprintf(l,"0 %d %d 2",s,(1<<16)|5);int w=write(f,l,n);printf("G attach %d\n",w);close(f);return w>0?0:-1;}
    }
    close(s);sleep(1);
  }
  return -1;}
/* the disk's README, and a file written, unmounted and read back */
static int disk(void){
  if(access("/dev/sda",F_OK))return 0;
  mkdir("/disk",0700);
  if(mount("/dev/sda","/disk","vfat",0,"iocharset=cp437")){
    if(errno==ENXIO)return 0;     /* the node is there a moment before the disk can be opened (device_add_disk) */
    perror("G disk");return 1;}
  char b[4096]={0};int f=open("/disk/readme.txt",O_RDONLY),n=read(f,b,sizeof b-1);close(f);
  for(char*p=b;*p;p++)if(*p=='\r'||*p=='\n')*p='~';
  printf("G disk readme %d '%s'\n",n,b);
  f=open("/disk/linux.txt",O_WRONLY|O_CREAT,0600);n=write(f,"written by Linux",16);close(f);
  if(umount("/disk")||mount("/dev/sda","/disk","vfat",MS_RDONLY,"iocharset=cp437"))perror("G disk again");
  memset(b,0,sizeof b);f=open("/disk/linux.txt",O_RDONLY);n=read(f,b,sizeof b-1);close(f);printf("G disk file %d '%s'\n",n,b);umount("/disk");
  return 1;}
int main(int c,char**v){
  setvbuf(stdout,0,_IOLBF,0);
  if(!strcmp(v[1],"mod")){for(int i=2;i<c;i++){int f=open(v[i],O_RDONLY);if(syscall(SYS_finit_module,f,"",0))printf("G mod %s failed\n",v[i]),perror("");close(f);}return 0;}
  if(attach(v[1],atoi(v[2])))return printf("G attach failed\n"),1;
  double end=now()+atoi(v[3]),t0=now();int ev=-1,hr=-1,tty=-1,sent=0,dsk=0;char line[4096];int ln=0;
  while(now()<end){
    if(ev<0){char n[64];for(int i=0;i<8;i++){sprintf(n,"/dev/input/event%d",i);int f=open(n,O_RDONLY|O_NONBLOCK);char nm[128]="";if(f<0)continue;struct input_id id;
        ioctl(f,EVIOCGNAME(128),nm);ioctl(f,EVIOCGID,&id);if(id.bustype==BUS_USB){ev=f;printf("G evdev %s '%s' %04x:%04x\n",n,nm,id.vendor,id.product);
          for(int ax=0;ax<ABS_CNT;ax++){struct input_absinfo ai;uint8_t m[8]={0};ioctl(f,EVIOCGBIT(EV_ABS,8),m);if(ax<64&&(m[ax/8]>>(ax%8)&1)&&!ioctl(f,EVIOCGABS(ax),&ai))printf("G axis %d %d..%d now %d\n",ax,ai.minimum,ai.maximum,ai.value);}break;}close(f);}}
    if(hr<0&&(hr=open("/dev/hidraw0",O_RDWR|O_NONBLOCK))>=0){int n;ioctl(hr,HIDIOCGRDESCSIZE,&n);printf("G hidraw report descriptor %d bytes\n",n);}
    if(tty<0&&(tty=open("/dev/ttyACM0",O_RDWR|O_NONBLOCK|O_NOCTTY))>=0){struct termios t;tcgetattr(tty,&t);cfmakeraw(&t);cfsetspeed(&t,B115200);tcsetattr(tty,TCSANOW,&t);
      printf("G ttyACM0 open\n");}
    if(tty>=0&&sent<3){char b[200];int n=0;for(int i=0;i<180;i++)b[n++]="abcdefghijklmnopqrstuvwxyz"[(i+sent)%26];b[n++]='\n';if(write(tty,b,n)==n)sent++;}
    if(hr>=0&&!sent&&now()-t0>8){uint8_t o[2]={0,200};int w=write(hr,o,2);printf("G output report written %d\n",w);sent=1;}
    struct input_event e;while(ev>=0&&read(ev,&e,sizeof e)==sizeof e)if(e.type==EV_KEY||e.type==EV_ABS)printf("G event %.3f type %d code %d value %d\n",now()-t0,e.type,e.code,e.value);
    char b[256];int n;while(tty>=0&&(n=read(tty,b,sizeof b))>0)for(int i=0;i<n;i++){if(b[i]=='\n'){line[ln]=0;printf("G tty %d chars '%s'\n",ln,line);ln=0;}else if(ln<4000)line[ln++]=b[i];}
    if(!dsk)dsk=disk();
    usleep(2000);
  }
  printf("G done\n");return 0;}
