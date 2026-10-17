// Four cells packed as {cell3, cell2, cell1, cell0}; each cell is {y[1:0],x[1:0]}.
// IDs: I=0, O=1, T=2, S=3, Z=4, J=5, L=6. Rotation increases clockwise.
// Include inside a module; the helper is a combinational constant lookup.
function [15:0] tetris16_cells;
    input [2:0] shape;
    input [1:0] turn;
    begin
        case (shape)
            3'd0: case (turn)
                2'd0: tetris16_cells = 16'h7654;
                2'd1: tetris16_cells = 16'hea62;
                2'd2: tetris16_cells = 16'hba98;
                default: tetris16_cells = 16'hd951;
            endcase
            3'd1: tetris16_cells = 16'h6521;
            3'd2: case (turn)
                2'd0: tetris16_cells = 16'h6541;
                2'd1: tetris16_cells = 16'h9516;
                2'd2: tetris16_cells = 16'h4569;
                default: tetris16_cells = 16'h1594;
            endcase
            3'd3: case (turn)
                2'd0: tetris16_cells = 16'h5421;
                2'd1: tetris16_cells = 16'h51a6;
                2'd2: tetris16_cells = 16'h5689;
                default: tetris16_cells = 16'h5904;
            endcase
            3'd4: case (turn)
                2'd0: tetris16_cells = 16'h6510;
                2'd1: tetris16_cells = 16'h9562;
                2'd2: tetris16_cells = 16'h459a;
                default: tetris16_cells = 16'h1548;
            endcase
            3'd5: case (turn)
                2'd0: tetris16_cells = 16'h6540;
                2'd1: tetris16_cells = 16'h9512;
                2'd2: tetris16_cells = 16'h456a;
                default: tetris16_cells = 16'h1598;
            endcase
            3'd6: case (turn)
                2'd0: tetris16_cells = 16'h6542;
                2'd1: tetris16_cells = 16'h951a;
                2'd2: tetris16_cells = 16'h4568;
                default: tetris16_cells = 16'h1590;
            endcase
            default: tetris16_cells = 16'h7654;
        endcase
    end
endfunction
