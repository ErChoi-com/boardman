import sys; ROOT=sys.argv[1]
s=open('/a/scripts/layout.py').read().replace("/a/wt'","%s'"%ROOT).replace("/a/wt/tests","%s/tests"%ROOT)
head,rest=s.split("p=go('F over In1'",1); exec(head)
S2=((1,1.53),); G=lambda b:zone(b,B,"GND",FULL)
def two(name,plant,t): go(name,lambda b:(G(b),plant(b)),t,layers=2,stack=S2)
gv=lambda b,xs,y:[V.via(b,"GND",(x,y)) for x in xs]
0 and two('2L 50 ohm, no pour',lambda b:T(b,"SIG",F,(105,60),(145,60),2.9),{"SIG":50})
0 and two('2L 50 ohm with GND pour whole top',lambda b:(T(b,"SIG",F,(105,60),(145,60),1.5),zone(b,F,"GND",FULL),gv(b,(110,140),70)),{"SIG":50})
0 and two('2L with pour on top, a via of other net beside',lambda b:(T(b,"SIG",F,(105,60),(145,60),1.5),zone(b,F,"GND",FULL),gv(b,(110,140),70),V.via(b,"+3V3",(120,61.5))),{"SIG":50})
def pr(w,g,b,x1=145): T(b,"USB_D+",F,(105,60-(w+g)/2),(x1,60-(w+g)/2),w);T(b,"USB_D-",F,(105,60+(w+g)/2),(x1,60+(w+g)/2),w)
0 and two('2L pair no pour',lambda b:pr(.8,.15,b),{"USB_*":90})
0 and two('2L pair with top pour',lambda b:(pr(.8,.15,b),zone(b,F,"GND",FULL),gv(b,(110,140),70)),{"USB_*":90})
0 and two('2L pair with top pour, 0.3 mm notch',lambda b:(pr(.8,.15,b),zone(b,F,"GND",FULL),gv(b,(110,140),70),V.via(b,"+3V3",(120,61.6))),{"USB_*":90})
four=dict(layers=4)
0 and go('4L single',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL)),{"SIG":50})
0 and go('4L pair',lambda b:(pr(.25,.15,b),zone(b,I1,"GND",FULL)),{"USB_*":90})
0 and go('4L single+pour',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL),zone(b,F,"GND",FULL),gv(b,(110,140),70)),{"SIG":50})
0 and go('4L pair+pour',lambda b:(pr(.25,.15,b),zone(b,I1,"GND",FULL),zone(b,F,"GND",FULL),gv(b,(110,140),70)),{"USB_*":90})
def corner(b):
    T(b,"SIG",F,(105,60),(120,60),.36);T(b,"SIG",F,(120,60),(125,65),.36);T(b,"SIG",F,(125,65),(145,65),.36)
0 and go('4L single 45 deg corners + pour',lambda b:(corner(b),zone(b,I1,"GND",FULL),zone(b,F,"GND",FULL),gv(b,(110,140),75)),{"SIG":50})
def pcorner(b):
    w=.25;p=.4;d=p*0.41421356
    T(b,"USB_D+",F,(105,60),(120,60),w);T(b,"USB_D+",F,(120,60),(125,65),w);T(b,"USB_D+",F,(125,65),(145,65),w)
    T(b,"USB_D-",F,(105,60+p),(120-d,60+p),w);T(b,"USB_D-",F,(120-d,60+p),(125-d,65+p),w);T(b,"USB_D-",F,(125-d,65+p),(145,65+p),w)
0 and go('4L pair 45 deg corners + pour',lambda b:(pcorner(b),zone(b,I1,"GND",FULL),zone(b,F,"GND",FULL),gv(b,(110,140),75)),{"USB_*":90})
def fan(b):
    pcorner(b); T(b,"USB_D+",F,(105,60),(103,58),.25); T(b,"USB_D-",F,(105,60.4),(103,62.4),.25)
0 and go('4L pair with fan-out ends + pour',lambda b:(fan(b),zone(b,I1,"GND",FULL),zone(b,F,"GND",FULL),gv(b,(110,140),75)),{"USB_*":90})
0 and go('4L single, stitching row of GND vias beside, no pour',lambda b:(T(b,"SIG",F,(105,60),(145,60),.36),zone(b,I1,"GND",FULL),gv(b,range(106,145,2),61)),{"SIG":50})
# A..D
def btw(b): T(b,"USB_D+",F,(105,57.5),(145,57.5),2);T(b,"USB_D-",F,(105,62.5),(145,62.5),2);zone(b,F,"GND",(103,58.8,147,61.2));gv(b,(104,),60)
0 and two('A between halves',btw,{"USB_*":80})
0 and two('B one side',lambda b:(pr(.8,.15,b),zone(b,F,"GND",(103,61.2,147,68)),gv(b,(104,),65)),{"USB_*":90})
0 and two('D floating',lambda b:(T(b,"SIG",F,(105,60),(145,60),2.9),zone(b,F,"GND",(103,61.65,147,68)),zone(b,F,"GND",(103,52,147,58.35))),{"SIG":50})
two('M8 pair even pours near the limit',lambda b:(pr(.8,.15,b),zone(b,F,"GND",FULL),gv(b,(110,140),70)),{"USB_*":89})
two('M8 pair even pours',lambda b:(pr(.8,.15,b),zone(b,F,"GND",FULL),gv(b,(110,140),70)),{"USB_*":90})
