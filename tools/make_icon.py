from PIL import Image, ImageDraw
S=1024
top=(252,60,68); mid=(250,45,72); bot=(214,15,53)
img=Image.new('RGB',(S,S)); px=img.load()
for y in range(S):
    for x in range(S):
        t=(x+y)/(2*S)
        if t<0.5: k=t*2; c=tuple(int(top[i]+(mid[i]-top[i])*k) for i in range(3))
        else: k=(t-0.5)*2; c=tuple(int(mid[i]+(bot[i]-mid[i])*k) for i in range(3))
        px[x,y]=c
d=ImageDraw.Draw(img,'RGBA'); W=(255,255,255,255)
# stems: left x 452-496 top y330, right x 720-764 top y268
d.rectangle([452,330,496,716],fill=W)
d.rectangle([720,268,764,654],fill=W)
# beam
d.polygon([(452,330),(764,268),(764,362),(452,424)],fill=W)
for cx,cy in [(400,716),(668,654)]:
    layer=Image.new('RGBA',(260,190),(0,0,0,0))
    ImageDraw.Draw(layer).ellipse([15,35,245,155],fill=W)
    layer=layer.rotate(16,expand=True,resample=Image.BICUBIC)
    img.paste(layer,(cx-layer.width//2,cy-layer.height//2),layer)
out='app/static/'
img.resize((512,512),Image.LANCZOS).save(out+'icon-512.png')
img.resize((192,192),Image.LANCZOS).save(out+'icon-192.png')
img.resize((180,180),Image.LANCZOS).save(out+'apple-touch-icon.png')
print('ok')
