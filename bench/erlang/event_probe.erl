%% Run actual nsime modules. All queue state belongs to the serial callback
%% process. The parallel entry point is deliberately outside this contract.
-module(event_probe).
-include("nsime_types.hrl").
-include("nsime_event.hrl").
-include("nsime_droptail_queue_state.hrl").
-include("nsime_packet.hrl").
-export([run/0, send_packet/3, arrive/2, depart/1]).

event(F, Args) ->
    #nsime_event{module=?MODULE, function=F, arguments=Args, eventid=make_ref()}.

schedule(Delay,F,Args) ->
    nsime_simulator:schedule({Delay,nano_sec},event(F,Args)).

root(Id, Start, Flight, Service) -> schedule(Start,send_packet,[Id,Flight,Service]).
grid(Id,N) -> root(Id,N rem 3,(N div 3) rem 3,N div 9).
send_packet(Id,Flight,Service) -> schedule(Flight,arrive,[Id,Service]).

observe(Code) ->
    Tick = nsime_time:value(nsime_simulator:current_time()),
    put(trace,get(trace)*1000 + Tick*10 + Code).

arrive(Id,Service) ->
    State = get(fifo),
    Packet = #nsime_packet{id=make_ref(),size=1,data= <<Id>>},
    New = nsime_droptail_queue:enqueue_packet(State,Packet),
    put(fifo,New),
    case New#nsime_droptail_queue_state.current_packet_count >
         State#nsime_droptail_queue_state.current_packet_count of
        true -> observe(1+Id), schedule(Service,depart,[Id]);
        false -> observe(3+Id)
    end.

depart(Id) ->
    {#nsime_packet{data= <<Id>>},New} = nsime_droptail_queue:dequeue_packet(get(fifo)),
    put(fifo,New),
    observe(5+Id).

scenario(Backend,I) ->
    {ok,Pid} = nsime_simulator:start(Backend),
    Ref = monitor(process,Pid),
    put(fifo,#nsime_droptail_queue_state{max_packet_count=1}),
    put(trace,0),
    case I of
        0 -> root(0,2,8,0), root(1,5,5,0);
        _ -> grid(0,(I-1) rem 27), grid(1,(I-1) div 27)
    end,
    simulation_complete = nsime_simulator:run(),
    true = nsime_droptail_queue:is_empty(get(fifo)),
    simulation_complete = nsime_simulator:stop(),
    receive {'DOWN',Ref,process,Pid,normal} -> ok after 5000 -> error(stop_timeout) end,
    get(trace).

%% Same input, allocation window and digest as bench/events.clvr.
%% Exercise the gb_trees scheduler directly, without a gen_server round trip.
delay(I,1) -> I;
delay(I,0) -> ((I*2654435761) band 16#ffffffff) rem 1000003.
insert(Q,Now,I,Mode) ->
    E = #nsime_event{time={Now+delay(I,Mode),nano_sec},module=?MODULE,
                     function=observe,arguments=[I],eventid=make_ref()},
    nsime_gbtrees_scheduler:insert(Q,E).
seed(I,I,_,Q) -> Q;
seed(I,W,Mode,Q) -> seed(I+1,W,Mode,insert(Q,0,I,Mode)).
drain(Q,Next,N,Mode,Count,Digest) ->
    case nsime_gbtrees_scheduler:remove_next(Q) of
        none -> N = Count, (Count bsl 32) bor Digest;
        {#nsime_event{time={Tick,nano_sec},arguments=[Label]},Q1} ->
            D = (Digest*65599 + Label + Tick) band 16#ffffffff,
            case Next < N of
                true -> drain(insert(Q1,Tick,Next,Mode),Next+1,N,Mode,Count+1,D);
                false -> drain(Q1,Next,N,Mode,Count+1,D)
            end
    end.

measure(N,W,Mode) ->
    erlang:garbage_collect(),
    T = erlang:monotonic_time(nanosecond),
    Q = seed(0,W,Mode,nsime_gbtrees_scheduler:create()),
    Digest = drain(Q,W,N,Mode,0,0),
    {erlang:monotonic_time(nanosecond)-T,Digest}.

run() ->
    {ok,Pid} = nsime_simulator:start(),
    Ref = monitor(process,Pid),
    E = schedule(10,observe,[1]),
    ok = nsime_simulator:cancel(E),
    simulation_complete = nsime_simulator:run(),
    0 = nsime_time:value(nsime_simulator:current_time()),
    simulation_complete = nsime_simulator:stop(),
    receive {'DOWN',Ref,process,Pid,normal} -> ok after 5000 -> error(stop_timeout) end,
    %% Repeated spontaneous ticks coalesce. Constant ordering can change
    %% a message pair's order even with the same sender.
    [5,10] = lists:foldl(fun diasca_probe:insert_in_agenda/2,[],[10,5,10]),
    A = {self(),1,20},
    B = {self(),1,10},
    [A,B] = diasca_probe:apply_reordering([A,B],unordered),
    [B,A] = diasca_probe:apply_reordering([A,B],constant_arbitrary_order),
    lists:foreach(fun(I) ->
        io:format("case ~B ~B ~B~n",[I,scenario(gb_trees,I),scenario(orddict,I)])
    end,lists:seq(0,729)),
    lists:foreach(fun({N,W,Mode}) ->
        measure(N,W,Mode),
        lists:foreach(fun(_) ->
            {Ns,Digest} = measure(N,W,Mode),
            io:format("sample ~B ~B ~B ~B ~B~n",[N,W,Mode,Ns,Digest])
        end,lists:seq(1,5))
    end,[{65536,65536,0},{65536,65536,1},{65536,1,0}]).
