import sys
from PIL import Image,ImageChops
for f in sys.argv[1:]:
    p=f'/tmp/claude-0/s/507577342354/scratchpad/partner/img/{f}.png'
    i=Image.open(p).convert('RGB');bg=Image.new('RGB',i.size,i.getpixel((0,0)));i=i.crop(ImageChops.difference(i,bg).getbbox());i.save(p)
