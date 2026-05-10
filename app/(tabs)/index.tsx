import { Text, View, StyleSheet, TouchableOpacity, Linking, Dimensions } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';

const { height, width } = Dimensions.get('window');
const SPACING = height * 0.05; // 5% spacing - used for equal gaps

export default function TabOneScreen() {
  const router = useRouter();

  const openWebsite = () => {
    Linking.openURL('http://birdnetpi.local');
  };

  const openLocalization = () => {
    router.push('/localization');
  };

  return (
    <SafeAreaView style={styles.safeArea}>
      <View style={styles.container}>
        <Text style={styles.title}>BirdNET</Text>
        
        <TouchableOpacity style={styles.cardBeige} onPress={openWebsite}>
          <Ionicons name="globe-outline" size={height * 0.06} color="#666" />
          <Text style={styles.cardText}>BirdNET PI Website</Text>
        </TouchableOpacity>

        <TouchableOpacity style={styles.cardPink} onPress={openLocalization}>
          <Ionicons name="radio-outline" size={height * 0.06} color="#666" />
          <Text style={styles.cardText}>Localization</Text>
        </TouchableOpacity>
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
    backgroundColor: '#B8E6D5',
  },
  container: {
    flex: 1,
    backgroundColor: '#B8E6D5',
    paddingHorizontal: width * 0.05,
    justifyContent: 'center',
    alignItems: 'center',
  },
  title: {
    fontSize: height * 0.035,
    fontWeight: 'bold',
    color: '#2F5233',
    marginBottom: SPACING, // Equal spacing to beige card
  },
  cardBeige: {
    backgroundColor: '#F5DEB3',
    width: '100%',
    height: height * 0.25,
    borderRadius: 15,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: SPACING, // Equal spacing to pink card
  },
  cardPink: {
    backgroundColor: '#F5B8A8',
    width: '100%',
    height: height * 0.25,
    borderRadius: 15,
    alignItems: 'center',
    justifyContent: 'center',
  },
  cardText: {
    fontSize: height * 0.022,
    fontWeight: '600',
    color: '#333',
    marginTop: 15,
  },
});