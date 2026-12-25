package online.slavok.whitelist.mixin;

import com.mojang.authlib.GameProfile;
//? if >=1.22 {
/*import net.minecraft.server.network.ServerLoginPacketListenerImpl;*/
//?} else {
import net.minecraft.server.network.ServerLoginNetworkHandler;
//?}
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.gen.Accessor;

// 26+ (unobfuscated) renamed ServerLoginNetworkHandler -> ServerLoginPacketListenerImpl
// and the GameProfile field profile -> authenticatedProfile, then 26.4 -> resolvedUserProfile.
//? if >=1.22 {
/*@Mixin(ServerLoginPacketListenerImpl.class)
public interface ServerLoginNetworkHandlerAccessor {
    //? if >=26.4 {
    /^@Accessor("resolvedUserProfile") GameProfile getProfile();
    ^///?} else {
    @Accessor("authenticatedProfile") GameProfile getProfile();
    //?}
}*/
//?} else {
@Mixin(ServerLoginNetworkHandler.class)
public interface ServerLoginNetworkHandlerAccessor {
    @Accessor GameProfile getProfile();
}
//?}
