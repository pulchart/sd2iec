10 trap 600
20 print chr$(147);"sd2iec drives.cfg test, c128"
30 m=4864:c=0:open 8,8,15
40 print#8,"c//:drives.cfg=//sd2test/:drives.cfg":gosub 400
50 if e=63 then print "there is a drives.cfg on the card,":print "rename it for this test":close 8:end
60 t$="copy drives.cfg":k=(e=0):gosub 500
70 if e then close 8:end
80 c=1:print#8,"xvl":gosub 400:t$="read drives.cfg":k=(e=0):gosub 500
90 if e then 140
100 open 9,9,15:gosub 200
110 print:print "take the card out, put it back":print "and press space"
112 getkey a$:print "key";asc(a$):if a$<>" " then 112
114 print "wait":sleep 2
120 print:print "after the card change":gosub 200
130 close 9
140 gosub 800:close 8:print:if f=0 then print "all ok":end
150 print f;"failed":end
200 gosub 400:gosub 450
210 print#8,"cd//sd2test/a":gosub 400:t$="8, cd":k=(e=0):gosub 500
220 poke m,0:bload"one",u8,b0,p4864:t$="8, load":k=(peek(m)=49):gosub 500
230 poke m,0:bload"inside",u9,b0,p4864:t$="9, load from d64":k=(peek(m)=68):gosub 500
240 print#9,"s:new":gosub 450
250 bsave"new",u9,b0,p4864 to p4900:gosub 450:t$="9, save":k=(e=0):gosub 500
260 print#9,"s:new":gosub 450:t$="9, scratch":k=(e=1):gosub 500
270 print#8,"cd//sd2test":gosub 400
280 print#8,"s:disk.d64":gosub 400:t$="mounted image is protected":k=(e=60):gosub 500
290 return
400 input#8,e,e$,t,s:return
450 input#9,e,e$,t,s:return
500 if k then print "ok   ";t$:return
510 print "fail ";t$;e;e$:f=f+1:return
600 trap:print "fail ";err$(er);" in";el
610 if c then gosub 800
620 close 8:close 9:end
800 print#8,"s//:drives.cfg":gosub 400:t$="delete drives.cfg":k=(e=1):gosub 500
810 print#8,"xv-":gosub 400:return
