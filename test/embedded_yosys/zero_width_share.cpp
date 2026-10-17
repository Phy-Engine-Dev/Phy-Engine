#include "kernel/yosys.h"
#include <fstream>
#include <iostream>

USING_YOSYS_NAMESPACE

static Cell *operation(Module *module, IdString name, IdString type,
                       SigSpec a, bool a_signed, SigSpec b, bool binary,
                       bool b_signed, SigSpec y)
{
    auto *cell=module->addCell(name,type);
    cell->setParam(ID::A_WIDTH,GetSize(a));
    cell->setParam(ID::A_SIGNED,a_signed);
    cell->setParam(ID::Y_WIDTH,GetSize(y));
    cell->setPort(ID::A,a);
    cell->setPort(ID::Y,y);
    if(binary) {
        cell->setParam(ID::B_WIDTH,GetSize(b));
        cell->setParam(ID::B_SIGNED,b_signed);
        cell->setPort(ID::B,b);
    }
    return cell;
}

int main(int argc,char **argv)
{
    if(argc!=2)return 2;
    yosys_setup();
    auto logs=logger().sink_scope();
    logger().add_sink<StderrLogSink>(false);
    Design design;
    auto *m=design.addModule(ID(zero_width_share));
    auto *a=m->addWire(ID(a),8),*b=m->addWire(ID(b),8),*sel=m->addWire(ID(sel));
    a->port_input=b->port_input=sel->port_input=true;
    a->port_id=1;b->port_id=2;sel->port_id=3;
    int port=4;
    for(int scenario=0;scenario<3;++scenario) {
        auto *y0=m->addWire(NEW_ID,8),*y1=m->addWire(NEW_ID,8);
        auto *y=m->addWire(IdString("\\y"+std::to_string(scenario)),8);
        y->port_output=true;y->port_id=port++;
        if(scenario==0) {
            operation(m,NEW_ID,ID($neg),SigSpec(),false,SigSpec(),false,false,y0);
            operation(m,NEW_ID,ID($neg),a,true,SigSpec(),false,false,y1);
        } else if(scenario==1) {
            operation(m,NEW_ID,ID($add),SigSpec(),false,b,true,false,y0);
            operation(m,NEW_ID,ID($add),a,true,b,true,true,y1);
        } else {
            operation(m,NEW_ID,ID($sub),a,false,SigSpec(),true,false,y0);
            operation(m,NEW_ID,ID($sub),a,true,b,true,true,y1);
        }
        m->addMux(NEW_ID,y0,y1,sel,y);
    }
    m->fixup_ports();
    Pass::call(&design,std::vector<std::string>{"share","-aggressive","-limit","20"});
    Pass::call(&design,std::vector<std::string>{"opt_clean"});
    int operations=0;
    for(auto *cell:m->cells())
        if(cell->type.in(ID($add),ID($sub),ID($neg))) {
            ++operations;
            if(GetSize(cell->getPort(ID::A))==0)return 3;
            if(cell->type!=ID($neg)&&GetSize(cell->getPort(ID::B))==0)return 4;
        }
    if(operations!=3)return 5;
    Pass::call(&design,std::vector<std::string>{"check"});
    Pass::call(&design,std::vector<std::string>{"write_verilog","-noattr",argv[1]});
    std::cout<<"ZERO_WIDTH_SHARE_FIXED operations="<<operations<<"\n";
}
