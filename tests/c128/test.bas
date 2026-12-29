10 on x goto 200,220,240,260,280,300,340
20 print chr$(147);"sd2iec test, c128"
30 m=4864:open 15,8,15:print#15,"xv-":gosub 900
40 print#15,"ui":gosub 900:print e$
50 print#15,"cd//sd2test/disk."+chr$(196)+"64":gosub 900
60 t$="cd image, shifted letter":k=(e=0):gosub 800
70 print#15,"cd"+chr$(95):gosub 900:print#15,"cd//sd2test/a":gosub 900
80 t$="cd directory":k=(e=0):gosub 800
90 print#15,"xv+9:0=//sd2test/b/":gosub 900
100 t$="device 9":k=(e=0):gosub 800
110 if e then 500
120 print#15,"xv+10:0=//sd2test/disk.d64":gosub 900
130 t$="device 10, d64":k=(e=0):gosub 800
140 if e then 500
190 x=1:poke m,0:load"one",8,1
200 t$="load one,8":k=(peek(m)=49):gosub 800
210 x=2:poke m,0:load"*",9,1
220 t$="load *,9 is first":k=(peek(m)=66):gosub 800
230 x=3:poke m,0:load"two",9,1
240 t$="load two,9":k=(peek(m)=50):gosub 800
250 x=4:poke m,0:load"*",8,1
260 t$="load *,8 is one":k=(peek(m)=49):gosub 800
270 x=5:poke m,0:load"*",9,1
280 t$="load *,9 is two":k=(peek(m)=50):gosub 800
290 x=6:poke m,0:load"*",10,1
300 t$="load *,10 is inside":k=(peek(m)=68):gosub 800
310 print#15,"cd//sd2test":gosub 900
320 print#15,"s:disk.d64":gosub 900:t$="mounted image is protected":k=(e=60):gosub 800
330 x=7:poke m+2047,0:load"big",8,1
340 gosub 700:t$="load 2 kb":gosub 800
400 print#15,"cd//sd2test/a":gosub 900:print#15,"s:new":gosub 900
410 bsave"new",u8,b0,p4864 to p6912:gosub 900
420 t$="save new,8":k=(e=0):gosub 800
430 poke m,0:poke m+2047,0:bload"new",u8,b0,p4864:gosub 700:t$="load new,8":gosub 800
440 bsave"new",u8,b0,p4864 to p6912:gosub 900
450 t$="save again is refused":k=(e=63):gosub 800
460 print#15,"s:new":gosub 900
470 t$="scratch new,8":k=(e=1):gosub 800
480 print#15,"cd//sd2test":gosub 900:print#15,"s:log":gosub 900
481 print#15,"xv+11:lp=//sd2test/log,s":gosub 900
482 if e=30 then print "skip lp device, not in this build":goto 500
483 t$="lp device 11":k=(e=0):gosub 800
484 if e then 500
485 open 4,11,7:print#4,"hello":close 4:sleep 4
486 l$="":open 2,8,2,"log,s,r":do:get#2,c$:l$=l$+c$:loop until st:close 2
487 k=(left$(l$,6)=chr$(5)+"cprt"+chr$(2))
488 k=k and (right$(l$,7)="hello"+chr$(13)+chr$(231))
489 t$="lp device records":gosub 800
500 print#15,"xv-":gosub 900:print#15,"s//sd2test/:log":gosub 900:close 15:x=0
510 print:if f=0 then print "all ok":end
520 print f;"failed":end
700 k=-1:for i=0 to 2047 step 3
710 if peek(m+i)<>(i*7+int(i/256) and 255) then k=0
720 next:return
800 if k then print "ok   ";t$:return
810 print "fail ";t$;e;e$:f=f+1:return
900 input#15,e,e$,t,s:return
