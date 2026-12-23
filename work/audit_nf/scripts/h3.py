s=open('/a/scripts/h2.py').read(); exec(s[:s.index("case('clean'")])
case("two local, one named CS#1",lambda p:SC.label_pin(S_(p),'R1.2','CS#1'))
case("two local, #RST",lambda p:SC.label_pin(S_(p),'R1.2','#RST'))
case("+5V symbol and label VIN#1",lambda p:SC.label_pin(S_(p),'R1.1','VIN#1'))
