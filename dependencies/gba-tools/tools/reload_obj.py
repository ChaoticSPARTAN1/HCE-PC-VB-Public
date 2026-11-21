"""Lossless reload-only OBJ rectangle splitting with a fixed tile/OAM budget."""
SHAPES={(8,8):(0,0),(16,16):(0,1),(32,32):(0,2),(64,64):(0,3),
        (16,8):(1,0),(32,8):(1,1),(32,16):(1,2),(64,32):(1,3),
        (8,16):(2,0),(8,32):(2,1),(16,32):(2,2),(32,64):(2,3)}

def cost(cells,read_block):
    return sum(w*h//64 for w,h,_ in {(c[2],c[3],read_block(c)) for c in cells})

def compact(cells,read_block,tile_limit=361,cell_limit=80):
    """Split one legal rectangle only if identical subblocks save enough tiles.

    Rectangles partition exactly the previous tiles: no pixel moves, overlaps,
    cropping or palette changes. The first fitting split in stable order wins.
    """
    if cost(cells,read_block)<=tile_limit:return list(cells)
    if len(cells)>=cell_limit:return None
    for index,(x,y,w,h,_,_) in enumerate(cells):
        for cw,ch in ((w//2,h),(w,h//2)):
            if (cw,ch) not in SHAPES:continue
            shape,size=SHAPES[cw,ch]
            parts=[(x,y,cw,ch,shape,size),
                   (x+(cw if cw!=w else 0),y+(ch if ch!=h else 0),cw,ch,shape,size)]
            result=list(cells[:index])+parts+list(cells[index+1:])
            if cost(result,read_block)<=tile_limit:return result
    return None

def source_cells(image):
    from PIL import Image
    pad=Image.new('RGBA',(256,160),(0,0,0,0));pad.paste(image,(16,0))
    alpha=pad.getchannel('A')
    occupied={(x,y) for y in range(0,160,8) for x in range(0,256,8)
              if alpha.crop((x,y,x+8,y+8)).getbbox()}
    order=sorted(SHAPES,key=lambda size:-(size[0]*size[1]))
    # Match the ordinary cooker's stable equal-area order.
    order=[(64,64),(64,32),(32,64),(32,32),(32,16),(16,32),(32,8),(8,32),(16,16),(16,8),(8,16),(8,8)]
    cells=[]
    while occupied:
        x,y=min(occupied,key=lambda p:(p[1],p[0]))
        for w,h in order:
            if x+w>256 or y+h>160:continue
            tiles={(xx,yy) for yy in range(y,y+h,8) for xx in range(x,x+w,8)}
            if tiles<=occupied:
                cells.append((x-16,y,w,h,*SHAPES[w,h]));occupied-=tiles;break
    def read(cell):
        x,y,w,h,_,_=cell
        return pad.crop((x+16,y,x+16+w,y+h)).tobytes()
    result=compact(cells,read)
    return result, cost(result,read) if result is not None else cost(cells,read)
