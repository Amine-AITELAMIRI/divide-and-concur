import {expect,it} from 'vitest';
import {displayQuad} from './Shared';
it('maps exact glyph corners into all rotated original page coordinate spaces',()=>{
 const q=[[10,20],[30,20],[10,40],[30,40]];
 expect(displayQuad(q,{width:100,height:200,rotation:0})).toEqual([[10,20],[30,20],[30,40],[10,40]]);
 expect(displayQuad(q,{width:200,height:100,rotation:90})).toEqual([[180,10],[180,30],[160,30],[160,10]]);
 expect(displayQuad(q,{width:100,height:200,rotation:180})).toEqual([[90,180],[70,180],[70,160],[90,160]]);
 expect(displayQuad(q,{width:200,height:100,rotation:270})).toEqual([[20,90],[20,70],[40,70],[40,90]]);
});
